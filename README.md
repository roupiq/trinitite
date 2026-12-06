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

Interfejs używa lokalnego Ollama i modelu `qwen3:1.7b`. Model przeszukuje
lokalne pliki `.txt`, `.md`, `.html` i `.htm`, a odpowiedzi oparte na
znalezionych fragmentach cytuje w panelu źródeł. Gdy baza nie ma pasujących
danych, model może odpowiedzieć z wiedzy ogólnej i jawnie zaznacza brak
lokalnych cytowań. Jawne wyszukiwanie mapy i planowanie tras działają
deterministycznie także bez dostępnego modelu; trasa jest pokazywana na mapie
obok rozmowy. Pozostałe zapytania bez Ollama wracają do trybu wyszukiwania
lokalnego. Interfejs używa lokalnie dołączonej biblioteki Leaflet 1.9.4 oraz
lokalnie wygenerowanych kafelków WebP w bazie MBTiles. Przeglądarka pobiera
wyłącznie widoczne kafelki z lokalnego serwera; przesuwanie i zoom nie
przetwarzają grafu dróg. Mapa obejmuje bbox kompletnego wyciągu OSM, poziomy
zoom 8–16 w interfejsie oraz drogi, ich nazwy, budynki, obszary zielone, wodę,
kolej i oznaczone punkty. Pełna baza zawiera również zoom 17, ale interfejs
ogranicza powiększenie o jeden poziom dla szybszego podglądu offline. Lokalny
graf routingu nadal odpowiada za planowanie trasy,
która jest nakładana na kafelki. Nie są używane publiczne serwery kafelków.
Budynki pojawiają się od zoomu 15; etykiety ulic są rozrzedzane i
deduplikowane między kafelkami, a punkty wyświetlają nazwy bez kropek-markerów.

Wygenerowana baza `data/osm/warsaw.mbtiles` nie jest dodawana do Gita
(katalog `data/` jest ignorowany). Zbudowana baza ma 260 444 160 bajtów
(około 248,4 MiB) i zawiera 90 607 kafelków. Do odtworzenia potrzebny jest
kompletny lokalny wyciąg XML OSM oraz Pillow:

```sh
python3 -m pip install -r requirements-map.txt
python3 -m trinitite.offline_tiles \
  --extract data/osm/tmp4ea66br1.osm.gz \
  --output data/osm/warsaw.mbtiles \
  --min-zoom 8 --max-zoom 17
```

Użyty wyciąg `data/osm/tmp4ea66br1.osm.gz` ma 259 083 069 bajtów i bbox
`20.653–21.408 E, 52.041–52.451 N`; w razie użycia innego kompletnego wyciągu
podaj jego ścieżkę w `--extract`.
MBTiles jest pochodną danych OpenStreetMap na licencji ODbL 1.0; atrybucja
„© OpenStreetMap contributors” jest stale widoczna na mapie.

Do szybkiego testowania zmian można zbudować mniejszy wycinek centrum Warszawy
(obejmuje trasę Wioślarska 8 → Plac Defilad 1), bez nadpisywania pełnej mapy:

```sh
.venv/bin/python -m trinitite.offline_tiles \
  --crop-from data/osm/warsaw.mbtiles \
  --output data/osm/warsaw-test.mbtiles \
  --bbox 20.99,52.21,21.05,52.25 \
  --min-zoom 8 --max-zoom 16
.venv/bin/python -m trinitite.ui_server \
  --port 8002 --map-tiles data/osm/warsaw-test.mbtiles
```

`--bbox` przyjmuje kolejno długość zachodnią, szerokość południową, długość
wschodnią i szerokość północną. `--crop-from` kopiuje istniejące kafelki bez
ponownego czytania źródła OSM i respektuje zakres zoomów. Pominięcie zoomu 17
zmniejsza liczbę testowych kafelków; domyślny limit generatora to teraz zoom
16, a pełny poziom 17 można jawnie włączyć przez `--max-zoom 17`. Ponowne
renderowanie kafelków ze źródła OSM nadal wymaga przetworzenia całego wyciągu.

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
