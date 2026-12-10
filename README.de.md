# Storage Steward · 存储管家

[English](README.md) · [简体中文](README.zh-CN.md) · Deutsch

Ein Speicher-Organizer für macOS mit lokalem Dashboard und einem Codex-MCP-Plugin. Dateinamen und Zielorte prüfen, beim Kopieren den Inhalt verifizieren und vor dem Entfernen lokaler Originale ausdrücklich bestätigen.

Lokale Ordner, externe Festplatten und freigegebene Cloud-Speicher werden in einem einzigen Dashboard verwaltet. Man kann selbst festlegen, wohin Dateien kommen, oder Codex einen begrenzten Teil des Inhalts lesen lassen, um einen Plan für Benennung, Einordnung und Ablage zu erstellen.

**Status: frühe Version, für macOS.** Der Ablauf für normale lokale Dateien hat automatische Tests; echte Cloud-Speicher und externe Geräte müssen in der eigenen Umgebung geprüft werden. Beim ersten Mal bitte wiederherstellbare Testdateien verwenden.

## Was es kann

- Nur lesender Metadaten-Index, Suche, Dateidetails und bei Bedarf Inhaltsextraktion aus Text bzw. textbasierten PDFs.
- Ziel, Dateiname und Ordner manuell festlegen; Codex kann über 9 MCP-Tools freigegebene Pläne erstellen und ausführen.
- Quellordner und Einordnungsregeln sowie Dateischutz wie „nicht in die Cloud“, „lokal behalten“, „nicht umbenennen“ und „nicht löschen“.
- Lokales atomares Umbenennen, Kopieren, Hoch- und Herunterladen in die bzw. aus der Cloud, Pausieren/Abbrechen, vollständige SHA-256-Prüfung durch Zurücklesen, Wiederherstellungsplan.
- Nach dem Kopieren bleibt das Original erhalten. Das Entfernen lokaler Originale muss separat bestätigt werden; danach werden Quellinhalt, Zielinhalt und Mac-Attribute erneut geprüft.
- Anbindung von Google Drive, OneDrive, WebDAV und anderen Backends über rclone. Die Kapazität kommt aus der tatsächlichen Verbindung; es sind keine persönlichen Accounts oder Tarifkontingente voreingestellt.
- Externe Geräte werden an ihre Identität gebunden; ein Gerät, das offline ist, kann kein gültiges Ziel sein. Diese Version arbeitet nicht mit iCloud und formatiert keine Datenträger.

## Schnellstart

Benötigt werden macOS und Python 3.12+; für Cloud-Funktionen zusätzlich [rclone](https://rclone.org/install/). Es ist kein Cloud-Account enthalten, und für das lokale Dashboard ist kein zusätzlicher API-Schlüssel für ein Modell nötig.

```sh
git clone https://github.com/yusongcao2004/storage-steward.git
cd storage-steward
python3.12 scripts/bootstrap.py
./打开存储管家.command
```

`bootstrap.py` legt für den aktuellen Benutzer unter `~/Documents/Codex/StorageStewardRuntime/venv` eine eigene Umgebung an und installiert die deklarierten Python-Abhängigkeiten. Eine bestehende Umgebung wird standardmäßig nicht überschrieben; für ein Upgrade muss ausdrücklich `--update` übergeben werden. Das Skript installiert weder rclone automatisch, noch richtet es Anmeldeobjekte ein, scannt Dateiinhalte oder verschiebt Dateien.

Das Startskript muss im Terminal ausgeführt oder im Finder doppelt angeklickt werden; ein Dateilink in einer Webseite oder einem Chat führt das Skript nicht aus. Alternativ lässt sich ein App-Einstieg für den Finder erzeugen:

```sh
python3.12 scripts/build_macos_app.py
open "build/Storage Steward.app"
```

Die erzeugte App bleibt im Ordner `build/` des Repositorys. Der Starter öffnet den Standardbrowser und startet bei Bedarf einen lokalen Dienst, der nur auf `127.0.0.1` lauscht. Das Schließen der Webseite stoppt bereits laufende Übertragungen nicht.

Beim ersten Start werden gängige lokale Ordner registriert; gescannt wird erst nach einem Klick auf „更新索引“ (Index aktualisieren). Nachdem ein Cloud-Speicher hinzugefügt und autorisiert wurde, werden Kapazität und Dateiliste des Accounts gelesen. Die genaue Bedienung steht in der [使用说明](使用说明.md).

## Codex-Plugin und eigenständiger MCP

Das Repository enthält die Standarddateien `.codex-plugin/plugin.json`, `.mcp.json` und `skills/`. Wenn die eigene Codex-Installation das lokale Gerüst `plugin-creator` mitbringt, kann man nach der Installation der Laufzeitumgebung Folgendes ausführen:

```sh
python3.12 scripts/install_personal.py
```

Es prüft die Voraussetzungen, legt ein Backup der vorhandenen Marketplace-Konfiguration an und fügt dann über das offizielle Gerüst ein persönliches Plugin hinzu. Gibt es schon eine Installation mit demselben Namen, bricht es ab, um nichts zu überschreiben. Nach der Installation eine neue Codex-Aufgabe starten, damit die Tools geladen werden. Das Skript hängt vom lokalen Gerüst ab; bei Versionen ohne dieses Gerüst kann man direkt das Dashboard nutzen oder den absoluten Pfad von `scripts/mcp-server` im Repository als stdio-MCP-Server konfigurieren.

Tools: `storage_overview`, `storage_files`, `storage_scan`, `storage_inspect`, `storage_plan`, `storage_execute`, `storage_control`, `storage_restore`, `storage_panel`. Automatische Ausführung gilt nur für Regeln, die der Benutzer ausdrücklich aktiviert hat; der MCP stellt keine Tools zum Löschen von Originalen oder zur Selbstfreigabe bereit.

## Datenschutz und Datenumfang

Der Quellcode enthält keine Dateilisten, Chatverläufe, Laufzeitdatenbanken, Screenshots, Account-Konfigurationen, Zugriffstoken oder kompilierten Apps. Laufzeitdaten liegen im privaten Datenordner des aktuellen Benutzers und dürfen nicht mit Issues, Screenshots oder Release-Paketen hochgeladen werden.

Der lokale Dienst bietet kein öffentliches Hosting und keine Telemetrie. Beim Einrichten eines Cloud-Speichers wird eine Verbindung zum jeweiligen Dienst hergestellt; bei der Inhaltsanalyse durch Codex werden die Auszüge, die man zum Lesen freigegeben hat, an den verwendeten Codex-Dienst übergeben. „Lokales Dashboard“ heißt also nicht, dass die Analyse durch das Modell vollständig offline läuft.

Ordner, Index, Aufgabenprotokolle und Dateinamen selbst können sensibel sein; die Metadaten-Sidecar-Dateien in der Cloud enthalten den ursprünglichen relativen Pfad, ACLs und erweiterte Attribute, die für die Wiederherstellung nötig sind, und brauchen genauso passende Cloud-Berechtigungen wie die Dateiinhalte. Das Projekt hat keinen verschlüsselten Tresor und kein unabhängiges Versions-Backup. Details in [SECURITY.md](SECURITY.md).

## Tests und Entwicklung

```sh
python3.12 scripts/bootstrap.py --update --dev
"$HOME/Documents/Codex/StorageStewardRuntime/venv/bin/python" -m pytest -q
node --check web/app.js
```

Die Tests nutzen temporäre Ordner und künstlich erzeugte Dateien und brauchen keinen persönlichen Cloud-Account. Die rclone-Tests verwenden dessen echtes lokales Backend sowie eine OAuth-Statusprüfung, die keinen Browser öffnet; fehlt rclone, werden diese Tests übersprungen. Sie belegen nicht, dass ein Hin- und Rücktransfer mit einem bestimmten echten Cloud-Account oder Gerät funktioniert hat.

Konfigurierbar sind `STORAGE_STEWARD_HOME` (privater Statusordner), `STORAGE_STEWARD_PYTHON` (das Python, das der Starter verwendet) und `STORAGE_STEWARD_RCLONE` (die rclone-Programmdatei). Bei der Entwicklung einen separaten Statusordner verwenden, damit Index und Pläne der alltäglichen Ordner nicht berührt werden.

Die Inhaltsextraktion dieser Version umfasst weder OCR noch ein vollständiges Verständnis von Office-Dateien oder Fotos; der Zeitpunkt des letzten Öffnens kann unbekannt sein. Projekt, Laufzeitumgebung, App-Bundles, symbolische Links und Cloud-Platzhalterdateien sind geschützt. Übertragungen großer Dateien brauchen temporären lokalen Speicherplatz; die Wiederherstellung hängt von den gespeicherten Archivkopien und Protokollen ab. Code-Review und automatische Tests sind keine Garantie für verlustfreies Arbeiten mit allen Dateisystemen und Cloud-Speichern.

## Wiederverwendung und Lizenz

Wiederverwendet werden [rclone](https://github.com/rclone/rclone) für die Cloud-Protokolle, das [offizielle MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) für MCP, die [Codex-Plugin-Struktur](https://developers.openai.com/plugins/build/plugins) als Einstieg und FastAPI/SQLite für den lokalen Dienst und den Index. restic oder Czkawka sind nicht integriert, und das Projekt ist nicht als vollständiges Backup-Werkzeug gedacht. Die Liste der Abhängigkeiten steht in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Der Projektcode steht unter der [MIT License](LICENSE). Issues und Pull Requests, die nur synthetisches Testmaterial enthalten, sind willkommen.
