# Changelog

## 0.17.27

- Wartungs-Dublettenprüfung zeigt zusätzlich visuell ähnliche, unterschiedliche Galerie-Fotomotive bei neu kodierten Bilddateien. Bestätigte Standortkonflikte blockieren eine Zusammenführung.
- Neue eng begrenzte Zusammenführung nach bestätigter identischer Objektadresse, zwei tatsächlich geprüften Originalfotopaaren und konsistentem Kaufumfang; abweichende Haupt-/Gesamtwohnfläche muss im Inserat explizit als Haupt- plus Gästehaus nachvollziehbar sein. Sicherung vor Zusammenführung unverändert.

## 0.17.26

- Schilcherland-Bilder aus Original-Lightbox-/Galerielinks statt zu kleiner Thumbnails. Nur ausdrücklich belegte Immobilien-Galerie erhält begrenzten Thumbnail-Fallback.
- Grundstücksfläche und expliziter Energieausweis auch im Beschreibungstext auslesen.

## 0.17.25

- Köppl Immobilien, Schilcherland Real, s REAL, Immobilien Resch und Schmuck Immobilien als regionale Direktquellen; klare Kaufangebote, geprüfte Ortszuordnung und PLZ-Filter. Mehrere Wohneinheiten oder unvollständige Angaben bleiben in der Prüfung.
- Dynamische Willhaben-Angebotsanzahl im generischen Beschreibungstext löst keine neue KI-Analyse aus; echte Preis- und Textänderungen bleiben relevant.

## 0.17.24

- PLZ-Kartenmarkierungen übernehmen vorhandene Postleitzahlen zuverlässig. Einzelne Orte können aktiviert oder entfernt werden, ohne alle bisherigen PLZ zu verlieren.
- Suchprofil-Formular erklärt alle fünf Portale; Inserat-Buttons benennen nicht fälschlich Willhaben.

## 0.17.23

- Suchprofile mit PLZ-Karte, mobiler Ortsauswahl, Reglern und exakten Zahlenfeldern; bestehende Profile und Werte bleiben erhalten.
- Zusätzliche Haus-Kaufportale Keinmakler und Raiffeisen Immobilien (Raiffeisen-Zugriff abhängig vom Portal; Fehler werden nicht als Offline-Inserate gewertet).
- Energieklasse ohne numerischen HWB erzeugt keinen erfundenen Energiekennwert; Wohnungsangebote werden zur Prüfung markiert.

## 0.17.22

- Musterbilder pro Hausakte gesammelt ausblenden und bei Bedarf wieder einblenden. Originaldateien bleiben erhalten.
- Ausgeblendete Bilder erscheinen weder in Galerie, Vorschauen und Titelbildauswahl noch in neuen KI-Analyseexporten.

## 0.17.21

- Karten-Popups zeigen das anklickbare Titelbild statt des langen Inseratstitels. Adresse, Preis, Wohnfläche, Bewertung und Google Maps bleiben sichtbar.

## 0.17.20

- Importierte Hausakten werden archiviert, wenn alle Inseratsquellen bei zwei getrennten Prüfungen eindeutig abgelaufen sind. Fehlgeschlagene Abrufe und noch online erreichbare Parallelangebote lösen keine Archivierung aus.
- Das Archiv trennt offline gegangene Inserate von bewusst abgelehnten Objekten.

## 0.17.19

- Übersicht und Hausakte verwenden dasselbe Titelbild. Die automatische Auswahl bevorzugt das Titelbild des Originalinserats, auch bei älteren Importen und unterschiedlichen Bildauflösungen.
- Die autorisierte Hausanalyse kann eine passende Außenansicht wählen, ohne zuvor gewählte Titelbilder zu überschreiben.

## 0.17.18

- Übersichtlicher App-Rahmen mit fester Navigation für Hausakten, Karte, Suche und Einstellungen.
- Kompakte Hausliste mit sichtbarer Suche, Sortierung und Filtern ohne Seitenwechsel.
- Hausakten mit Preis, Bewertung und Standort oben; Sprunglinks zu Bildern und Quellen. Analyse-, Import- und Verwaltungsdetails sind aufklappbar.

## 0.17.17

- Neue Hauskarte mit Preis-Pins, Budgetfilter und direkten Links zu den Hausakten. Bestätigte Adressen werden dem BEV-Adressregister zugeordnet; Akten ohne eindeutigen Kartenpunkt bleiben separat sichtbar.

## 0.17.16

- Google Maps ist direkt über eine Pill auf dem Titelbild und auf den Hausakten-Karten erreichbar. Die Beschriftung unterscheidet genaue Adresse, eingegrenzte Lage und Inseratsort.

## 0.17.15

- Weblinks in Standortbelegen sind in allen Hausakten direkt anklickbar, auch in bereits gespeicherten Belegen.

## 0.17.14

- Zeigt den recherchierten Standort direkt im Kopfbereich jeder Hausakte, getrennt von der Ortsangabe des Inserats.
- Genaue Adressen und eingegrenzte Lagen können mit Beleg gespeichert werden. Vorhandene bestätigte Exposé-Adressen bleiben erhalten.
- Token-geschützter API-Endpunkt ändert ausschließlich den recherchierten Standort.

## 0.17.13

- Behebt die Ursache neuer Willhaben-Medienrückstaus direkt beim Parsen: pro Fotoschlüssel wird nur ein Datensatz erzeugt, Originalauflösung bevorzugt und Vorschau nur ersatzweise verwendet.
- Unterschiedliche Bild-IDs und unterschiedliche Inseratsquellen bleiben eigenständige Bilder; Reihenfolge der Galerie bleibt erhalten.
- Ergänzt Regressionstests für die Varianten- und Identitätsprüfung.


## 0.17.12

- Korrigiert Medien-Importstau: Willhaben `_thumb`, `_hoved` und Originalbild werden als drei Größen desselben Fotos erkannt; der Reparaturlauf lädt bevorzugt nur das vollständige Foto mit Fallback auf Vorschau und markiert ungenutzte Duplikate als übersprungen.
- Fortlaufende Medienanalyse bleibt auf 30 Foto-Familien pro Aufruf begrenzt, mit detaillierten Downloadfehlern und ohne Wegwerfen bereits vorhandener Bilder.
- Bei der Dublettenprüfung werden automatisch angehängte Wohnflächen-/Preis-/Portal-Suffixe im Inseratstitel ignoriert; die inhaltlichen Wohn-/Grund-/Preisdaten müssen dennoch übereinstimmen.


## 0.17.11

- Token-geschützte Wartungs-API zur Diagnose ausstehender Mediendateien samt heruntergeladenen Bildern, URL-Dubletten und Fehlerstatistik.
- Gezielt doppelte/URL-lose Medienverweise aus der Pending-Liste nehmen und kleine Pakete fehlender Dateien nachladen.
- Geprüfte doppelte Hausakten können einschließlich Medien, Quellen und Belegen zusammengeführt werden; zuvor werden SQLite-Datenbank und Quelldateien lokal gesichert.
- Veraltete Angebote können ohne Datenverlust in das wiederherstellbare Ablehnungsarchiv verschoben werden.


## 0.17.10

- Bereits importierte Analyseergebnisse werden anhand der stabilen `analysis_request_id` als erledigt erkannt, selbst wenn ältere Export-Zeitstempel in der Pipeline einen Rückstau vortäuschen.
- Echte Folgeaufträge bei neuen Quellen/Snapshots bleiben offen; keine falsche Erledigt-Markierung bei abweichender ID oder `refresh_after_current`.
- Eindeutig als `Erfolgreich Verkauft!` gekennzeichnete Angebote erscheinen nicht länger in der Analyse-Warteschlange; Hausakten und gespeicherte Analysen werden nicht gelöscht.
- Regressionstests für Auftrags-ID, vorgemerkte Aktualisierungen und Verkaufsstatus.


## 0.17.9

- Fehlende Initialisierung der Analyse-Auftragskennung nach der endgültigen ZIP-Exportregistrierung korrigiert.
- Im Direktmodus bleiben aktive Analysepakete und Snapshots bei neuen Inseratänderungen erhalten; Folgeanalysen werden erst nach erfolgreichem Rückimport vorbereitet.
- Gleiche unveränderte Analysepakete behalten ihre Auftrags-ID, und mehrfache automatische Exporte können einen laufenden Auftrag nicht stillschweigend ungültig machen.
- Regressionstests für Paketstabilität, vorgemerkte Aktualisierungen und Rückimport ergänzt.


## 0.17.8

- Explizite Neuanalyse erzeugt auch bei unverändertem Inhalt eine neue Auftrags-ID; bisherige Bewertung bleibt bis zum Rückimport sichtbar.
- Authentifizierter API-Neustart per prepare?force=true und Sammelauftrag requeue (bis zu fünf Hausakten).
- Manuelle Wiederholungs-Schaltfläche verwendet im Direktmodus den erzwungenen lokalen Export.


## 0.17.7

- Token-geschützte direkte HA-MCP-Analyse: offene Aufträge, Manifest, paginierte Text-/Dateiblöcke, kompakte JPEG-Vorschau und Ergebnisimport.
- Bestehendes Analysepaket einschließlich Exposé-Text, Bildern, Bewertungsformat und eindeutiger Auftragskennung wiederverwendet.
- Paket-Snapshot und Auftragsprüfung verhindern veraltete Ergebnisimporte; doppelte Rückgabe wird nicht erneut gespeichert.
- Optionaler lokaler Analyseexport (`direct_analysis_enabled`, standardmäßig aus). GitHub bleibt bis zum verifizierten Umstieg erhalten.


## 0.17.6

- Separater optionaler E-Mail-Alarm für erstmals gefundene passende oder prüfenswerte Immobilieninserate ergänzt
- Jede Benachrichtigung enthält Titel, direkt anklickbaren Inseratslink, Preis/Flächen und bis zu zwei eingebettete Vorschaubilder aus bereits vorhandenen Suchdaten; bei blockierten Bildern bleibt der Link erhalten
- Versandhistorie pro kanonischer Inserats-URL wird dauerhaft gespeichert: keine Wiederholung bei Folgesuchen, Preisänderung oder erneutem Onlinegehen, auch nicht profilübergreifend
- Zustellung nach SMTP-Fehlern mit 15 Minuten Wiederholsperre; bereits verschickte Mails werden nicht erneut versendet
- Neue Einstellung `new_listing_email_enabled` (standardmäßig aus); bestehende Gmail-SMTP-Zugangsdaten werden wiederverwendet
- Automatische `HAUSCHECK_EXPORT`-Analyse-Mails bleiben weiterhin gesperrt, GitHub-Analyse läuft unverändert
- Regressionstests für Neu-/Alt-Kandidaten, Filter, Duplikate, Mailinhalt, Bilder und Versandwiederholung ergänzt


## 0.17.5

- Wiederholte automatische `HAUSCHECK_EXPORT`-E-Mails bei erneut gefundenen/aktualisierten Immobilien unterbunden
- Neue und aktualisierte Inserate starten weiterhin nur den bestehenden idempotenten GitHub-Analyseauftrag; doppelte unveränderte Aufträge bleiben gesperrt
- Gmail-Export ist nur noch durch die ausdrücklich manuelle Aktion der Hausakte möglich; bestehende Gmail-Zugangsdaten und der Ergebnis-Import bleiben erhalten
- Der veraltete Schalter `gmail_auto_send_on_import` ist standardmäßig aus und löst auch bei alten gespeicherten Einstellungen keinen automatischen Versand mehr aus
- Regressionstests für automatischen Versand-Guard und manuellen Versand ergänzt


## 0.17.4

- Hausaktenübersicht verwendet bevorzugt vorhandene lokale Galeriebilder statt externer Makler-Bildlinks, die im Browser oft blockiert werden
- manuell gewähltes Titelbild hat Vorrang; falls nicht gesetzt, wird die lokal gespeicherte Portal-Vorschau beziehungsweise ein anderes verfügbares Galeriebild verwendet
- fehlende oder nicht zulässige lokale Bilddateien werden übersprungen; externe Bilder werden nur ohne lokales Bild als Rückfall verwendet
- dieselbe Priorisierung korrigiert das Titelbild im Hausaktenkopf
- Regressionstests für lokale Vorschaubilder, Titelbild-Priorität und Hotlink-Rückfall ergänzt
- Add-on-Version auf 0.17.4 erhöht

## 0.17.3

- erwartbare IMAP-Anmelde-, Netzwerk-, DNS- und TLS-Fehler erzeugen keinen `Internal Server Error` mehr
- Gmail-Fehler `AUTHENTICATIONFAILED Invalid credentials` wird im Posteingang mit konkretem Hinweis auf das 16-stellige Google-App-Passwort angezeigt
- normales Google-Passwort und vollständige Gmail-Adresse werden in der Hilfemeldung eindeutig voneinander abgegrenzt
- technische Fehler bleiben im Add-on-Protokoll sichtbar, ohne Zugangsdaten offenzulegen
- Regressionstests für Gmail-Anmeldefehler, DNS-Fehler und sichere Fehlermeldungen ergänzt
- Add-on-Version auf 0.17.3 erhöht

## 0.17.2

- Home-Assistant-App-Store kann direkt aus HausCheck unter `Einstellungen → HausCheck-Updates` neu geladen werden
- neue Releases werden damit sichtbar, ohne auf den zeitgesteuerten Repository-Check zu warten
- Supervisor-Zugriff ist ausschließlich für den offiziellen Endpunkt `/store/reload` vorgesehen
- verbindlicher Release-Guard prüft Versionsnummer, Changelog, Syntax, Tests und den veröffentlichten `main`-Stand
- Release-Ablauf und Ursache des wiederholten scheinbaren Updatefehlers dauerhaft im Repository dokumentiert
- Add-on-Version auf 0.17.2 erhöht

## 0.17.1

- `Postfach jetzt prüfen` verwendet unter Home-Assistant-Ingress wieder den korrekten POST-Endpunkt
- E-Mail-Karten öffnen unabhängig von einem abschließenden Schrägstrich die richtige Nachricht
- `Zuordnen`, `Ignorieren` und die Rückkehr zum Posteingang behalten Ingress-Präfix und Nachrichten-ID bei
- Regressionstests für alle Posteingangs- und Detailaktionen ergänzt
- Add-on-Version auf 0.17.1 erhöht

## 0.17.0

- eigener IMAP-Posteingang für weitergeleitete Hausunterlagen ergänzt
- neue E-Mails werden lokal als Original-EML archiviert und mit Anhängen, Bildern und erkannten Objektdaten aufbereitet
- ausdrücklich keine automatische Zuordnung und keine automatische Hausakte: jede E-Mail wartet im Bereich `E-Mail-Posteingang` auf eine manuelle Entscheidung
- E-Mail kann einer bestehenden Hausakte zugeordnet, als neue Hausakte angelegt oder ignoriert werden
- nach der manuellen Zuordnung können Dokumente, Bilder, Feldnachweise und die bestehende KI-Analyse übernommen beziehungsweise aktualisiert werden
- doppelte Nachrichten werden anhand von Message-ID beziehungsweise Inhalts-Hash erkannt
- IMAP-Server, Postfach, Passwort, Ordner, Abrufintervall und Gelesen-Markierung sind in den Add-on-Einstellungen konfigurierbar
- Add-on-Version auf 0.17.0 erhöht

## 0.16.1

- Android-/Home-Assistant-Dateidialog für den manuellen Import nicht mehr auf unzuverlässige MIME-Filter beschränkt
- Gmail-E-Mails werden als `.eml` auch bei `application/octet-stream`, `text/plain`, fehlender Dateiendung oder generischem Android-Dateityp erkannt
- Dateiinhalt wird vor dem Import sicher geprüft; nicht unterstützte Dateien bleiben abgelehnt
- mehrere E-Mails, PDFs und Bilder können weiterhin gemeinsam importiert werden
- Regressionstests für EML-, PDF-, JPEG- und PNG-Erkennung ergänzt
- Add-on-Version auf 0.16.1 erhöht

## 0.16.0

- Hausakten können aus mehreren heruntergeladenen Gmail-Nachrichten (`.eml`), PDFs und Bildern angelegt werden
- E-Mail-Text, PDF-Anhänge und eingebettete Bilder werden automatisch extrahiert
- erkannte Objektdaten werden vor dem Speichern mit Feldherkunft und Konflikthinweisen angezeigt
- Original-E-Mails, Dokumente und Bilder werden in der Hausakte archiviert
- doppelte Anhänge und Bilder werden anhand ihres Inhalts erkannt
- bestehende KI-Analyse kann nach dem Import automatisch gestartet werden
- Add-on-Version auf 0.16.0 erhöht

## 0.15.1

- automatische Suchläufe erzeugen für inhaltlich identische Analysepakete keine neue Auftragskennung mehr
- fachlicher Paket-Fingerprint ignoriert Zeitstempel, wechselnde Parser-Textausschnitte, Trackingparameter und ZIP-Metadaten
- ein bereits hochgeladener oder bereits importierter identischer Auftrag wird nicht erneut nach GitHub übertragen
- eine laufende Analyse wird durch spätere automatische Such- oder Quellenaktualisierungen nicht mehr ersetzt
- echte Änderungen während eines laufenden Auftrags werden vorgemerkt und nach dem Ergebnis zu höchstens einem Folgeauftrag zusammengefasst
- Feldnachweise werden semantisch verglichen; wechselnde Snippets und Whitespace gelten nicht mehr als neue Information
- Bild-URL-Parameter gelten nicht mehr als neues Bild, sofern der stabile Bildinhalt beziehungsweise die kanonische URL gleich bleibt
- der manuelle Button `Analyse erneut anstoßen` erzwingt weiterhin bewusst einen neuen Auftrag
- Regressionstest des nächtlichen Automatismus vollständig erfolgreich
- Add-on-Version auf 0.15.1 erhöht

## 0.15.0

- gewachsene Such-Wrapper durch einen eindeutigen finalen Suchablauf ersetzt
- Portal- und Detailseiten werden pro Lauf nur einmal geladen; kurz aufeinanderfolgende Abrufe verwenden einen begrenzten Arbeitsspeicher-Cache
- bereits geparste unveränderte Detailseiten werden nicht erneut geparst
- Peisser-Detailpakete und Parserergebnisse werden zwischen Suche und Vorab-Deduplizierung wiederverwendet
- starke eindeutige Faktenübereinstimmungen werden vor Bilddownloads geprüft; nur uneindeutige Fälle benötigen die visuelle Cross-Portal-Prüfung
- ohne vorhandene Hausakten werden keine nutzlosen Vorschaubilder zur Duplikatsuche geladen
- Medienbereinigung läuft nach einem tatsächlichen neuen Bilddownload genau einmal und in einem Worker-Thread
- Preis- oder Textänderungen ohne neue Bilder starten keine vollständige Galeriebereinigung mehr
- automatische Suchprofile erhalten zwischen den Läufen eine kurze Schonpause; alle Profile werden weiterhin vollständig ausgeführt
- fehlerhafte Willhaben-Parameter wie `areaId=['8551']` werden beim Start und unmittelbar vor dem Abruf zu `areaId=8551` repariert
- temporäre Portalfehler der HTTP-500-Klasse werden einmal kontrolliert wiederholt
- Suchprotokoll zeigt Laufzeit, Netzwerkabrufe, Cachetreffer sowie vermiedene Bild- und Bereinigungsläufe
- Live-Prüfung erfolgreich mit Willhaben, ImmobilienScout24 und Peisser Immobilien
- Add-on-Version auf 0.15.0 erhöht

## 0.14.9

- jedes neue Analysepaket erhält eine eindeutige `analysis_request_id`
- Rückgabeformat und Analyseprompt verlangen die unveränderte Auftragskennung im Ergebnis
- alte Ergebnisse derselben Hausakte können einen neueren Export nicht mehr fälschlich abschließen
- Übergangsprüfung weist Legacy-Ergebnisse zurück, deren Analysezeitpunkt vor dem jüngsten Export liegt
- veraltete Ergebnisse werden nach `results/done/stale` archiviert und aus `results/pending` entfernt
- das aktuelle Export-ZIP bleibt bei einem veralteten Ergebnis erhalten und wird weiter zur Analyse angeboten
- der GitHub-Artifact-Workflow behandelt eine leere Pending-Warteschlange als normalen erfolgreichen Zustand
- bei leerer Warteschlange wird `latest_artifact.json` auf `status: empty` gesetzt, damit kein alter Artifact-Zeiger erneut verarbeitet wird
- Add-on-Version auf 0.14.9 erhöht

## 0.14.8

- GitHub-Dateien werden mit einem `httpx`-kompatiblen DELETE-Aufruf zuverlässig entfernt
- erfolgreich importierte Analyseergebnisse bleiben nicht mehr in `results/pending` hängen
- Ergebnisse für bereits gelöschte Hausakten werden einmalig nach `results/done/orphaned` verschoben statt alle fünf Minuten erneut Fehler zu erzeugen
- zugehörige veraltete Export-ZIPs werden beim Aufräumen ebenfalls entfernt
- manueller Suchlauf startet als Hintergrundauftrag und blockiert die Oberfläche nicht mehr bis zum Ende aller Portal- und Detailabfragen
- wiederholtes Antippen startet keinen zweiten parallelen Lauf desselben Suchprofils
- gespeicherte Dashboardfilter werden ohne 307-Redirect angewandt; die Startseite antwortet unter Home-Assistant-Ingress direkt mit HTTP 200
- Add-on-Version auf 0.14.8 erhöht

## 0.14.7

- fehlerhaften Home-Assistant-Optionsnamen `github_b64_imae_max_size` korrigiert, der das Update auf 0.14.6 blockierte
- veralteten GitHub-Base64-Bildtest aus dem Bootstrap und aus dem produktiven Lauf entfernt
- Base64-Testmodul und seine Export-Routen gelöscht
- KI-Bilder werden ausschließlich über das normale größenoptimierte Analysepaket übertragen
- bestehende Base64-Optionsnamen bleiben vorübergehend nur zur Home-Assistant-Updatekompatibilität erhalten und werden nicht mehr verwendet
- Add-on-Version auf 0.14.7 erhöht

Ältere Versionshinweise bleiben über die Git-Historie des Repositorys nachvollziehbar.
