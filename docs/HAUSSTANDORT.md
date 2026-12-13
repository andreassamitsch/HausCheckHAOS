# Standort des Hauses (ab HausCheck Pro 0.17.14)

Der recherchierte Standort erscheint oben in der Hausakte vor der Bewertung. Er ist von der Ortsangabe des Inserats getrennt und wird bei einer Inseratsaktualisierung nicht aus dieser Ortsangabe neu abgeleitet.
Ab 0.17.15 werden HTTP(S)-Quellen im Belegfeld automatisch als klickbare Links angezeigt, auch in bestehenden Hausakten.

Ab 0.17.16 erscheint der Google-Maps-Link automatisch auf dem Titelbild der Hausakte und in der Aktenübersicht. Ohne bestätigte Adresse unterscheidet die Beschriftung eine eingegrenzte Lage vom bloßen Inseratsort.

## Recherche und Speichern

1. Prüfe, dass die Belege zum angebotenen Objekt gehören; eine Makleradresse oder eine ungefähre Inseratsmarkierung zählt nicht als Nachweis.
2. **Genaue Adresse**: Nur bei einem nachvollziehbaren Beleg hinterlegen, etwa einer eindeutigen Objektadresse in Unterlagen oder einem eindeutigen Abgleich von Gebäudemerkmalen mit Orthofoto, Straßenansicht und einem amtlichen Adresspunkt. Speichere Quelle und Abgleichmerkmale im Belegfeld.
3. **Eingegrenzte Lage (nicht bestätigt)**: Wenn sich nur ein Straßenabschnitt, Ortsteil oder Suchgebiet abgrenzen lässt, dieses samt Begründung separat hinterlegen. Keine unbestätigte Hausnummer als genaue Adresse eintragen.
4. **Noch nicht ermittelt**: Ohne belastbare Eingrenzung bleibt der recherchierte Standort leer. Die Suchregion oder allgemeine Ortsangabe des Inserats allein ist kein Rechercheergebnis.

Manuell: **Hausakte → Bearbeiten → Standort des Hauses → Standort speichern**. Angabe und Beleg bleiben in der Hausakte, nicht im Quellcode. Bestehende bestätigte Exposé-Adressen werden angezeigt; vorhandene Adressen nicht ohne neuen belastbaren Beleg überschreiben.

## API für die Standortrecherche

Über den vorhandenen authentifizierten HausCheck-Zugang:

- `GET /api/chatgpt/houses/{house_id}`: `house.researched_location` mit Status `exact`, `approximate` oder `unknown`.
- `PUT /api/chatgpt/houses/{house_id}/location`: JSON mit `exact_address` **oder** `approximate_area` und dem Feld `basis` für Quelle/Begründung. Genaue und ungefähre Angabe nicht gemeinsam senden. Nur der recherchierte Standort wird geschrieben; die Ortsangabe des Inserats bleibt unverändert.
- Verwende den bestehenden API-Token als Bearer-Header und veröffentliche weder Token noch Hausakt-Inhalte. Nach dem Speichern mit GET prüfen, dass Hausakte, Status und Wert stimmen. Ein leeres JSON-Objekt löscht einen bestehenden Standort; nicht für ergebnislose Recherchen verwenden.
