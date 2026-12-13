plugins {
    kotlin("jvm") version "2.5.0"
    application
}
kotlin { jvmToolchain(21) }
application { mainClass.set("ha.music.MainKt") }
dependencies {
    implementation("com.github.MetrolistGroup.innertubex:innertubex:96a4731632ef132eee52c8bdfd028c2dd62e194a")
    implementation("io.ktor:ktor-client-okhttp:3.6.2")
    implementation("io.ktor:ktor-client-content-negotiation:3.6.2")
    implementation("io.ktor:ktor-serialization-kotlinx-json:3.6.2")
}
