package ha.music

import com.metrolist.innertubex.InnerTube
import com.metrolist.innertubex.cipher.YouTubeCipherService
import com.metrolist.innertubex.extraction.AudioQuality
import com.metrolist.innertubex.extraction.ContentHints
import com.metrolist.innertubex.extraction.ExtractedStream
import com.metrolist.innertubex.extraction.InnerTubeExtractor
import com.metrolist.innertubex.extraction.YtConfigParserImpl
import com.metrolist.innertubex.sabr.ExperimentalSabrApi
import com.metrolist.innertubex.sabr.SabrAudioStream
import io.ktor.client.HttpClient
import io.ktor.client.engine.okhttp.OkHttp
import io.ktor.client.plugins.HttpTimeout
import io.ktor.client.plugins.contentnegotiation.ContentNegotiation
import io.ktor.client.request.header
import io.ktor.client.request.prepareGet
import io.ktor.client.statement.bodyAsChannel
import io.ktor.http.HttpHeaders
import io.ktor.http.Url
import io.ktor.serialization.kotlinx.json.json
import io.ktor.utils.io.readAvailable
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.flow.collect
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import kotlin.system.exitProcess

private const val MAX_BYTES = 32L * 1024 * 1024

private fun allowedMedia(url: String): Boolean = runCatching {
    val value = Url(url)
    value.protocol.name == "https" && value.port == 443 &&
        value.user == null && value.password == null &&
        value.host.let { it == "googlevideo.com" || it.endsWith(".googlevideo.com") } &&
        value.encodedPath == "/videoplayback"
}.getOrDefault(false)

@OptIn(ExperimentalSabrApi::class)
private suspend fun capture(http: HttpClient, stream: ExtractedStream, file: File, duration: Long, started: Long): String {
    val expected = stream.contentLengthBytes
    require(expected == null || expected in 1..MAX_BYTES)
    var written = 0L
    val bootstrap = stream.sabrBootstrap
    val transport = if (bootstrap != null) "sabr" else "direct"
    var ready = false
    val resolvedMs = (System.nanoTime() - started) / 1000000
    fun markReady() {
        if (ready) return
        val marker = File(file.path + ".ready")
        val tmp = File(file.path + ".ready.tmp")
        tmp.writeText(buildJsonObject {
            put("video_id", stream.videoId)
            put("duration", duration)
            put("itag", stream.itag)
            put("transport", transport)
            put("resolved_ms", resolvedMs)
            put("ready_ms", (System.nanoTime() - started) / 1000000)
            put("initial_bytes", written)
        }.toString())
        Files.move(tmp.toPath(), marker.toPath(), StandardCopyOption.ATOMIC_MOVE)
        ready = true
    }
    file.outputStream().buffered().use { out ->
        if (bootstrap != null) {
            val size = bootstrap.contentLengthBytes ?: expected
            require(size == null || size in 1..MAX_BYTES)
            var endMs = 0L
            SabrAudioStream(http, bootstrap, maxRequestsWithoutProgress = 2).chunks().collect { chunk ->
                check(chunk.startRange == written && chunk.endRangeExclusive <= (size ?: MAX_BYTES))
                check(chunk.endRangeExclusive - written == chunk.data.size.toLong())
                out.write(chunk.data)
                out.flush()
                written = chunk.endRangeExclusive
                val start = chunk.startMs
                val length = chunk.durationMs
                if (start != null && length != null && start >= 0 && length >= 0 && start <= Long.MAX_VALUE - length) {
                    endMs = maxOf(endMs, start + length)
                }
                if (endMs >= minOf(2500L, bootstrap.durationMs) && written > 4096) markReady()
            }
            check(written > 0 && (size == null || written == size))
            check(bootstrap.durationMs > 0 && endMs >= bootstrap.durationMs - maxOf(2000L, bootstrap.durationMs / 100))
        } else {
            // Use the ordinary library-provided direct representation only.
            // A rejected request fails closed; no alternate token or access workaround.
            require(allowedMedia(stream.audioUrl))
            val size = requireNotNull(expected)
            val chunk = stream.rangeChunkSizeBytes.coerceIn(64 * 1024L, 1024 * 1024L)
            while (written < size) {
                val start = written
                val end = minOf(size - 1, start + chunk - 1)
                http.prepareGet(stream.audioUrl) {
                    stream.headers.filterKeys {
                        it.lowercase() !in setOf("range", "accept-encoding", "cookie", "authorization", "host", "connection")
                    }.forEach { (name, value) -> header(name, value) }
                    header(HttpHeaders.Range, "bytes=$start-$end")
                    header(HttpHeaders.AcceptEncoding, "identity")
                }.execute { response ->
                    check(response.status.value == 206)
                    check(response.headers[HttpHeaders.ContentRange] == "bytes $start-$end/$size")
                    val channel = response.bodyAsChannel()
                    val buffer = ByteArray(32768)
                    while (written <= end) {
                        val count = channel.readAvailable(buffer, 0, minOf(buffer.size.toLong(), end-written+1).toInt())
                        check(count >= 0)
                        if (count > 0) {
                            out.write(buffer, 0, count)
                            written += count
                            if (!ready && written >= minOf(65536L, size)) {
                                out.flush()
                                markReady()
                            }
                        }
                    }
                }
            }
        }
    }
    check(written in 1..MAX_BYTES)
    markReady()
    return transport
}

@OptIn(ExperimentalSabrApi::class)
fun main(args: Array<String>) {
    if (args.contentEquals(arrayOf("--health"))) {
        println("innertubex 96a4731632ef132eee52c8bdfd028c2dd62e194a")
        return
    }
    var destination: File? = null
    try {
        require(args.size == 3 && args[0].matches(Regex("[A-Za-z0-9_-]{11}")))
        val started = System.nanoTime()
        val id = args[0]
        val cookieFile = File(args[1])
        require(cookieFile.length() in 1..16384)
        val cookie = cookieFile.readText().trim()
        require(cookie.isNotEmpty() && cookie.none { it == '\r' || it == '\n' || it == '\u0000' })
        val file = File(args[2])
        destination = file
        require(!file.exists())
        runBlocking {
            withTimeout(90000L) {
                HttpClient(OkHttp) {
                    engine { config { followRedirects(false); followSslRedirects(false) } }
                    install(HttpTimeout) {
                        requestTimeoutMillis = 30000
                        connectTimeoutMillis = 10000
                        socketTimeoutMillis = 15000
                    }
                    install(ContentNegotiation) { json(Json { ignoreUnknownKeys = true }) }
                    followRedirects = false
                }.use { http ->
                    val tube = InnerTube(http)
                    try {
                        tube.cookie = cookie
                        require(tube.hasSapCookieAuth())
                        val cipher = YouTubeCipherService(http)
                        val extractor = InnerTubeExtractor(YtConfigParserImpl(http, tube, cipherService = cipher), cipher, tube)
                        val stream = requireNotNull(extractor.extract(id,
                            ContentHints(wantVideo = false, sabrFirst = true)
                                .withStreamCapabilities(allowHls = false, allowSabr = true, allowBoundedRange = true),
                            audioQuality = AudioQuality.HIGH))
                        require(stream.videoId == id)
                        require(stream.mimeType in setOf("audio/webm", "audio/mp4"))
                        val duration = stream.mediaMetadata?.durationSeconds
                            ?: stream.sabrBootstrap?.durationMs?.let { (it + 999) / 1000 }
                        require(duration != null && duration in 1..900)
                        val transport = capture(http, stream, file, duration, started)
                        println(buildJsonObject {
                            put("video_id", id)
                            put("duration", duration)
                            put("size", file.length())
                            put("itag", stream.itag)
                            put("transport", transport)
                        }.toString())
                    } finally {
                        tube.close()
                    }
                }
            }
        }
    } catch (error: Exception) {
        destination?.delete()
        // Never print exception messages, request URLs, headers or cookie data.
        System.err.println("innertubex_failed " + error::class.simpleName)
        exitProcess(1)
    }
}
