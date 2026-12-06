# Trinitite

Lokalny pomocnik kryzysowy, który ma działać bez Internetu. Pierwszy prototyp
koncentruje się na wyszukiwaniu w lokalnych materiałach RCB i poradnika
bezpieczeństwa, pokazywaniu źródeł oraz zapisywaniu raportów na urządzeniu.

## Zakres prototypu

- Lokalny agent dostępny przez ACP/stdio w JetBrains IDE (Air).
- Lokalne źródła wiedzy z widocznymi cytowaniami.
- Pobieranie i odświeżanie wybranych materiałów z gov.pl, kiedy Internet jest
  dostępny; zapis w `data/govpl/` pozwala korzystać z ostatniej kopii offline.
- Lokalne raporty/incydenty.

Agent ACP korzysta z lokalnego Ollama i lokalnego wyszukiwania. Raport ani zmiana
zgłoszenia drogowego nie są zapisywane bez jednorazowej zgody operatora w
kliencie ACP. Prototyp nie zastępuje służb ratunkowych ani profesjonalnej porady.

## Podział pracy dla 3 osób

### Osoba 1 — agent, model lokalny i ACP

- Zaimplementowano adapter do lokalnego Ollama; połączenia są ograniczone do
  loopback, bez zdalnych endpointów.
- Serwer ACP po stdio znajduje się w `trinitite/acp_server.py`.
- Przygotowano przykład `~/.jetbrains/acp.json` w
  `config/acp.example.json`; należy podmienić ścieżki na lokalne.
- Zintegrowano narzędzia `search_knowledge` i `save_report`; zapis raportu
  wymaga każdorazowej zgody operatora.

### Osoba 2 — wiedza lokalna i cytowania

- Rozszerzyć `trinitite/knowledge.py` o ekstrakcję tekstu z pobranych HTML/PDF
  oraz wyszukiwanie odpowiednie dla wybranego modelu (np. RAG).
- Utrzymywać listę źródeł w `config/govpl_sources.txt`; sprawdzać aktualność,
  pochodzenie i licencję materiałów.
- Zapewnić, że odpowiedź wskazuje plik/sekcję, a brak źródła jest zgłaszany
  zamiast uzupełniania zmyśloną informacją.

### Osoba 3 — raporty, synchronizacja i testy/demo

- Rozbudować `trinitite/reports.py` o pola incydentu, historię i kopię
  zapasową; zmiany zapisywane przez agenta powinny być widoczne operatorowi.
- Utrzymywać pobieranie gov.pl i sprawdzić scenariusz: pobranie online, odcięcie
  Internetu, dalsze działanie z lokalną kopią.
- Przygotować test end-to-end w JetBrains Air, instrukcję uruchomienia, demo
  i prezentację.

### Wspólny kontrakt i kolejność

1. Najpierw uzgodnić format wyników wyszukiwania (`text`, `source`, `section`)
   i zapis raportu, żeby moduły można było łączyć równolegle.
2. Najpierw uruchomić ACP z prostą odpowiedzią i potwierdzić lokalny model.
3. Następnie podłączyć wyszukiwanie, cytowania i zapis raportu.
4. Na końcu wykonać test bez Internetu i przećwiczyć prezentację.

Planowanie tras działa wyłącznie na lokalnym grafie dróg Warszawy z OSM.
Zgłoszone zamknięcia są lokalne, wygasają po dwóch godzinach i nie są
potwierdzeniem bieżącej sytuacji drogowej.

## Uruchomienie szkieletu

Wymagany jest Python 3.10+, Ollama i model pobrany przed odłączeniem Internetu.
Serwer ACP korzysta ze standardowej biblioteki Pythona i nie wymaga połączenia z
Internetem:

```sh
python3 -m venv .venv
ollama pull qwen3:1.7b
```

`qwen3:1.7b` to model Q4_K_M (około 1,4 GB) z obsługą wywołań narzędzi.
Powinien działać na nowszych telefonach z odpowiednią ilością wolnej pamięci.
`ollama pull` pobiera model na urządzenie, na którym działa Ollama. Na Androidzie
lub iOS użyj lokalnej aplikacji inferencyjnej obsługującej ten model.

### Testowanie przez ACP

Jednorazowe zapytanie przez lokalnego klienta testowego (komunikacja z agentem
odbywa się przez ACP/stdio):

```sh
.venv/bin/python -m trinitite.acp_client "Znajdź na mapie ulicę Marszałkowską"
```

Uruchomienie interaktywnej sesji:

```sh
.venv/bin/python -m trinitite.acp_client
```

Aby dodać agenta w JetBrains AI Assistant, skopiuj
`config/acp.example.json` do `~/.jetbrains/acp.json` i zastąp wszystkie
`/absolute/path/to/trinitite` rzeczywistą ścieżką projektu. Agent zgłasza
wywołania narzędzi przez `session/update`; przed zapisem raportu lub zmianą
zgłoszenia drogi prosi klienta o jednorazową zgodę przez
`session/request_permission`.

### Lokalny interfejs WWW (prototyp)

Uruchom interfejs wraz z lokalnym serwerem wyszukiwania:

```sh
python3 -m trinitite.ui_server
```

Otwórz `http://127.0.0.1:8000`. Serwer udostępnia pliki z `ui/` i lokalne
wyszukiwanie w `data/govpl/`; można wskazać inny katalog przez
`TRINITITE_DATA_DIR` lub opcję `--data-dir`. Serwer nasłuchuje wyłącznie na
loopback, a interfejs i API nie wymagają Internetu.
Przed pierwszym uruchomieniem przygotuj bazę mapy poleceniem
`bash scripts/build_offline_map.sh`; serwer domyślnie oczekuje pliku
`data/osm/warsaw-openfreemap.mbtiles`.

Interfejs używa lokalnego Ollama i modelu `qwen3:1.7b`. Model przeszukuje
lokalne pliki `.txt`, `.md`, `.html` i `.htm`, a odpowiedzi oparte na
znalezionych fragmentach cytuje w panelu źródeł. Gdy baza nie ma pasujących
danych, model może odpowiedzieć z wiedzy ogólnej i jawnie zaznacza brak
lokalnych cytowań. Jawne wyszukiwanie mapy i planowanie tras działają
deterministycznie także bez dostępnego modelu; trasa jest pokazywana na mapie
obok rozmowy. Pozostałe zapytania bez Ollama wracają do trybu wyszukiwania
lokalnego. Interfejs renderuje lokalne kafelki wektorowe OpenMapTiles za pomocą
MapLibre GL JS; styl Liberty, fonty, sprite’y i biblioteka renderująca są
dołączone w `ui/vendor/`. Serwer podaje kafelki z lokalnej bazy MBTiles przez
`/vector-tiles/{z}/{x}/{y}.pbf`, a przeglądarka pobiera tylko kafelki widoczne
w bieżącym widoku. Ulice, etykiety, budynki, zieleń, woda, kolej i POI są
renderowane z pełnych warstw OSM; graf trasowania pozostaje oddzielny i
lokalny, a wyznaczona trasa jest nakładana na mapę. Aplikacja nie odpytuje
publicznych serwerów kafelków ani nie buforuje ich zawartości. Widoczna
atrybucja wskazuje OpenFreeMap, OpenMapTiles i OpenStreetMap.

Wygenerowana baza `data/osm/warsaw-openfreemap.mbtiles` nie trafia do Gita
(katalog `data/` jest ignorowany). Baza ma 113 147 904 bajty (około 108 MiB),
zawiera 5 890 kafelków w zoomach 8–15 i obejmuje bbox
`20.653–21.408 E, 52.041–52.451 N`. Interfejs umożliwia zoom do 16 przez
powiększenie kafelków zoomu 15. Mapa działa bez sieci po wygenerowaniu bazy;
jej zakres nie obejmuje całego kraju.

Do ponownego zbudowania mapy użyj kompletnego wyciągu
`data/osm/tmp4ea66br1.osm.gz` i polecenia:

```sh
bash scripts/build_offline_map.sh
```

Wymagane są JDK 25+, `osmium` i Git. Pierwsze uruchomienie pobiera przypięty
kod profilu Planetiler OpenMapTiles, jego zależności Mavenowe i pomocnicze
źródła Natural Earth/water. Cache tych źródeł może zajmować około 820 MiB
(m.in. około 754 MiB water polygons i 65 MiB lake centerlines); nie są to
gotowe kafelki. Konwersja wyciągu i budowanie są lokalne. Kod buildera i
pobrane źródła pozostają w ignorowanym `data/osm/`. Wyciąg OSM ma około
248 MiB, a wynikowa baza około 108 MiB; skrypt uruchamia JVM z limitem heap
4 GiB. Wersja Planetiler jest przypięta w skrypcie, żeby wynik dało się
odtworzyć. Sam wyciąg OSM nie jest przechowywany w Git i musi być dostępny pod
podaną ścieżką przed uruchomieniem skryptu.

Dla szybkiego sprawdzenia trasy Wioślarska 8 → Plac Defilad 1 można użyć
przygotowanej lokalnie bazy testowej:

```sh
.venv/bin/python -m trinitite.ui_server \
  --port 8002 --map-tiles data/osm/warsaw-openfreemap-test.mbtiles
```

Nowe wyciągi wektorowe są pochodnymi danych OpenStreetMap (ODbL 1.0) oraz
OpenMapTiles (CC BY 4.0); kod stylu Liberty jest na BSD-3-Clause, jego projekt
kartograficzny zawiera elementy CC BY 3.0 i CC BY 4.0 zgodnie z dołączonymi
licencjami, a kod OpenFreeMap jest na MIT. MapLibre GL JS ma BSD-3-Clause,
a Noto Sans SIL OFL 1.1. Licencje i warunki atrybucji są dołączone obok
zasobów w `ui/vendor/`, w szczególności w
`ui/vendor/openfreemap/LICENSE.md` i `LIBERTY-LICENSE.md`.

Konwersja dużego pliku używa
strumieniowego parsera i dyskowego indeksu SQLite, więc nie buduje całego grafu
w pamięci RAM:

```sh
python3 -m pip install -r requirements-map.txt
python3 -m trinitite.osm_map
```

W panelu mapy wpisz początek i cel jako nazwę miejsca/ulicy z mapy albo
współrzędne `szerokość, długość` (np. `52.2297, 21.0122`). W polu utrudnień
można podać nazwy lub oznaczenia dróg, np. `S8, A2`. Agent udostępnia modelowi
narzędzia `search_map`, `plan_route`, `report_road_closure`,
`clear_road_closure` i `list_road_closures`; narzędzie trasowania używa tych
samych danych co formularz.
Zamknięcia są zgłoszeniami użytkownika, automatycznie wygasają po 2 godzinach,
a czasy trasy są przybliżone — bez informacji o ruchu na żywo. Dane mapy
pochodzą z OpenStreetMap i są udostępniane na licencji ODbL; atrybucja jest
widoczna w panelu mapy. API (`POST /api/chat`, `POST /api/route`,
`GET /api/map`, `GET /api/articles?query=...` i `GET /api/health`) jest lokalne.

Jeśli Ollama nie uruchamia się automatycznie jako usługa, uruchom ją osobno
poleceniem `ollama serve`. JetBrains uruchamia agenta automatycznie po
skonfigurowaniu `~/.jetbrains/acp.json`; przykład i opis konfiguracji są w
sekcji „Testowanie przez ACP”.

Pozostałe polecenia lokalne:

```sh
.venv/bin/python -m trinitite sync-gov
.venv/bin/python -m trinitite sync-gov --watch --interval 300
.venv/bin/python -m trinitite search "blackout"
.venv/bin/python -m trinitite ask "Co zrobić podczas długotrwałego braku prądu?"
.venv/bin/python -m trinitite report "Przykładowy raport operatora"
.venv/bin/python -m unittest discover -s tests
```

Konfiguracja modelu: `TRINITITE_MODEL` (domyślnie `qwen3:1.7b`),
`TRINITITE_OLLAMA_NUM_CTX` (domyślnie `8192`) oraz `TRINITITE_OLLAMA_URL`
(domyślnie `http://127.0.0.1:11434`). Adres musi wskazywać na loopback; adapter
odrzuca zdalne adresy i przekierowania poza urządzenie.
Ścieżka danych konfigurowana jest przez `TRINITITE_DATA_DIR`.

`sync-gov` wykonuje jedną próbę pobrania. `--watch` ponawia ją co 300 sekund
domyślnie, dopóki proces działa (można uruchomić go w osobnym terminalu).
Jeśli łączność wróci tylko na krótko, synchronizacja może ją wykorzystać przy
kolejnej próbie; nie da się pobierać danych, gdy program nie działa albo
połączenie nie jest dostępne podczas próby. Pobieranie jest ograniczone do
HTTPS i domeny `gov.pl` oraz jej subdomen. ETag/Last-Modified ograniczają
ponowne pobieranie, gdy serwer je obsługuje.

Lista pobieranych adresów znajduje się w `config/govpl_sources.txt`. Są to
materiały Rządowego Centrum Bezpieczeństwa i oficjalny poradnik bezpieczeństwa.
Pobrane pliki i metadane pozostają lokalnie w `data/govpl/`; dane nie są
automatycznie wysyłane dalej. Sprawdź warunki ponownego wykorzystania materiałów
przed dystrybucją aplikacji lub kopii tych plików.
