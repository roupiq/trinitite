# Trinitite

**Repozytorium z kodem źródłowym:** https://github.com/roupiq/trinitite

![Zdjęcie próbek trinititu](docs/trinitite.jpg)

*Próbki trinititu. Fot. [Shaddack](https://commons.wikimedia.org/wiki/User:Shaddack),
[Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Trinitite-pieces2.jpg),
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).*

Podczas kryzysu dostęp do sieci i rozproszonych instrukcji może być ograniczony.
Trinitite to lokalny asystent kryzysowy, który przeszukuje przygotowane wcześniej
materiały, pokazuje cytowane źródła i udostępnia mapę oraz planowanie tras dla
Warszawy. Interfejs działa lokalnie; po pobraniu modelu, dokumentów i danych mapy
podstawowe funkcje mogą być używane bez połączenia z Internetem.

## Uruchomienie w skrócie

Pełna instrukcja instalacji zależności znajduje się niżej. W systemie Linux/WSL,
po przygotowaniu środowiska, Ollama oraz lokalnych materiałów i danych mapy:

```sh
make setup
make model-bielik-4.5b
make sync-gov
make map
TRINITITE_MODEL=SpeakLeash/bielik-4.5b-v3.0-instruct:Q8_0 make ui
```

Interfejs otwiera się pod `http://127.0.0.1:8000`. Model Bielik 4.5B Q8 zajmuje
około 5,1 GB; `make sync-gov` wymaga Internetu. Do uruchomienia wystarczy też
inny model opisany w sekcji „Wybór modelu Ollama”.

## Zakres prototypu

- Lokalny agent dostępny przez ACP/stdio w JetBrains IDE (Air).
- Lokalne źródła wiedzy z widocznymi cytowaniami.
- Pobieranie i odświeżanie wybranych materiałów z gov.pl, kiedy Internet jest
  dostępny; zapis w `data/govpl/` pozwala korzystać z ostatniej kopii offline.
- Lokalne raporty/incydenty.

Agent ACP korzysta z lokalnego Ollama i semantycznego wyszukiwania RAG. Raport ani zmiana
zgłoszenia drogowego nie są zapisywane bez jednorazowej zgody operatora w
kliencie ACP. Prototyp nie zastępuje służb ratunkowych ani profesjonalnej porady.

## Stack i architektura

- **Python 3.10+**: lokalny serwer WWW/API, ekstrakcja tekstu, wyszukiwanie,
  agent i narzędzia mapowe.
- **Ollama**: uruchamianie lokalnego modelu rozmowy oraz modelu embeddingów.
- **RAG**: dokumenty są dzielone na fragmenty; kandydaci są wstępnie wybierani
  leksykalnie, następnie szeregowani semantycznie według podobieństwa embeddingów.
  Wyniki odpowiedzi zawierają cytowania do lokalnych plików. Tekst dokumentów i
  embeddingi są buforowane w SQLite.
- **Źródła/dane**: jawna lista URL-i w `config/govpl_sources.txt`; pobrane kopie
  w `data/govpl/`. To lokalna kolekcja dokumentów, nie osobny publiczny dataset.
  Zawartość zależy od synchronizacji na danym urządzeniu.
- **Mapa**: OpenStreetMap dla Warszawy, lokalny graf drogowy oraz kafelki
  wektorowe MBTiles renderowane przez MapLibre GL JS.
- **Interfejs**: HTML, CSS i JavaScript; dostępny także agent ACP/stdio dla IDE.

Pipeline: operator synchronizuje wybrane źródła i pobiera modele, aplikacja
parsuje dostępne dokumenty oraz przygotowuje/buforuje fragmenty i embeddingi,
a następnie dobiera lokalne fragmenty do pytania, przekazuje kontekst modelowi i
wyświetla odpowiedź wraz z cytowaniami. Jeśli pasujące lokalne źródła nie zostaną
znalezione, odpowiedź powinna ten brak ujawnić.

## Użyte modele

- Model rozmowy zależy od konfiguracji `TRINITITE_MODEL`. Domyślnie jest to
  `qwen3:1.7b`; projekt udostępnia też cele dla Bielik 1.5B/4.5B/Minitron i PLLuM.
- Domyślny model embeddingów to `nomic-embed-text` (`TRINITITE_EMBEDDING_MODEL`).
- Modele działają lokalnie przez Ollama; aplikacja nie korzysta z zewnętrznego
  API generatywnego.

Planowanie tras działa wyłącznie na lokalnym grafie dróg Warszawy z OSM.
Zgłoszone zamknięcia są lokalne, wygasają po dwóch godzinach i nie są
potwierdzeniem bieżącej sytuacji drogowej.

## Pierwsze uruchomienie (Linux/WSL)

Po sklonowaniu repozytorium zainstaluj zależności, pobierz modele i graf dróg,
a następnie uruchom interfejs:

```sh
make install-deps
make model
make sync-gov
make map
make ui
```

`make install-deps` instaluje przez apt Python 3, `venv`, GNU Make i curl,
sprawdza wymóg Python 3.10+, uruchamia oficjalny instalator Ollama, a następnie
tworzy `.venv` i instaluje projekt. Może poprosić o hasło sudo. Jeśli Ollama
jest już dostępna w `PATH`, jej instalacja jest pomijana. Obsługiwane są Debian,
Ubuntu, Mint i ich pochodne.

`make setup` tworzy lokalne środowisko `.venv`; `make model` pobiera model
czatu i embeddingów; `make sync-gov` pobiera lokalne źródła; `make map` buduje
lokalny graf drogowy OSM Warszawy; `make build` buduje wheel w `dist/`; `make
test` uruchamia testy. Do renderowania mapy wektorowej potrzebny jest dodatkowo
plik `data/osm/warsaw-openfreemap.mbtiles` — jego budowanie opisano niżej.
Jeśli Ollama nie uruchamia się jako usługa, uruchom `ollama serve` w osobnym
terminalu. W WSL polecenia wykonuj wewnątrz dystrybucji i używaj Ollama
dostępnej z tej samej dystrybucji.

Jeśli zależności systemowe są już zainstalowane, można pominąć instalator:

```sh
make setup
make model
```

Można też przygotować samo środowisko ACP ręcznie:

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
`make model` pobiera skonfigurowany model czatu wraz z modelem embeddingów
`nomic-embed-text`, używanym do semantycznego wyszukiwania lokalnych materiałów.

### Wybór modelu Ollama

Domyślnie używany jest `qwen3:1.7b`. Gotowe cele udostępniają także polskie
modele Bielik i PLLuM:

```sh
make model-bielik-1.5b
make model-bielik-4.5b
make model-bielik-minitron-7b
make model-pllum
make model-pllum-tools
```

`make model-bielik-1.5b` i `make model-bielik-4.5b` pobierają odpowiednio
[Bielik 1.5B Q8 (ok. 1,7 GB)](https://ollama.com/SpeakLeash/bielik-1.5b-v3.0-instruct)
i [Bielik 4.5B Q8 (ok. 5,1 GB)](https://ollama.com/SpeakLeash/bielik-4.5b-v3.0-instruct).
`make model-bielik-minitron-7b` pobiera
[Bielik Minitron 7B Q4_K_M](https://ollama.com/SpeakLeash/bielik-minitron-7B-v3.0-instruct)
(ok. 4,5 GB), który Ollama oznacza jako obsługujący narzędzia.

`make model-pllum` pobiera [PLLuM 8B](https://ollama.com/PRIHLOP/PLLuM:8b)
(ok. 16 GB); `make model-pllum-tools` pobiera społecznościowy
[PLLuM 12B](https://ollama.com/antoniprzybylik/pllum:12b) (ok. 25 GB), który
Ollama oznacza jako obsługujący narzędzia. Bielik 1.5B, Bielik 4.5B i PLLuM 8B
mogą nie obsługiwać narzędzi. Gdy Ollama zgłosi dokładnie, że model nie
obsługuje narzędzi, aplikacja ponawia zapytanie bez schematów narzędzi i
wyraźnie ostrzega, że trasowanie ani zapisy nie zostały wykonane. Obsługa mapy
i zapisów wymagają modelu z wywołaniami narzędzi.

Każdy cel pobiera również `nomic-embed-text`. Inny model czatu można pobrać
przez `make model MODEL=<tag>`, a wybrać przy uruchomieniu przez
`TRINITITE_MODEL=<tag> make ui`. Dla przykładu, domyślny wcześniej używany
`llama3.2:1b` jest nadal dostępny jako `make model MODEL=llama3.2:1b`.

### Testowanie przez ACP

Jednorazowe zapytanie przez lokalnego klienta testowego (komunikacja z agentem
odbywa się przez ACP/stdio):

```sh
.venv/bin/python -m trinitite.acp_client "Znajdź na mapie ulicę Marszałkowską"
```

### Konwersja PDF do Markdown

Konwerter Docling jest opcjonalny i instaluje się go osobno:

```sh
.venv/bin/python -m pip install -e '.[pdf-conversion]'
.venv/bin/python -m trinitite.pdf_to_rag_md ./pdfy ./data/converted/govpl
TRINITITE_DATA_DIR=./data/converted make ui
```

Wyniki `.md` zachowują strukturę katalogów oraz metadane źródłowe z pliku
`<nazwa>.json`, jeśli taki sidecar istnieje obok PDF-a. Skanowane pliki można
przetworzyć z `--ocr`; `--force` ponawia konwersję, a `--delete-originals`
usuwa PDF dopiero po zapisaniu Markdowna i metadanych. Domyślne minimum 200
znaków można zmienić przez `--min-chars`. Katalog wynikowy jest podkatalogiem
`govpl`, którego aplikacja używa jako bazy wiedzy przy podanym `TRINITITE_DATA_DIR`.
Wykryte ilustracje trafiają do katalogów `*_artifacts` i są podlinkowane w
Markdownie; indeks ilustracji zawiera dostępne podpisy i numery stron. Obecny RAG
indeksuje tekst, więc zachowanie obrazów nie oznacza jeszcze wyszukiwania ich
treści wizualnej.

W WSL uruchamiaj polecenia z katalogu repozytorium wewnątrz dystrybucji Linux
i używaj Ollama dostępnej w tej samej dystrybucji. Jeśli Ollama działa po
stronie Windows, jej serwer musi być osiągalny z WSL pod adresem skonfigurowanym
dla aplikacji.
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
znalezionych fragmentach cytuje w panelu źródeł. Zweryfikowany odnośnik do
oficjalnego źródła otwiera się online, a gdy strona jest niedostępna, interfejs
udostępnia lokalną kopię. Gdy baza nie ma pasujących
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
`GET /api/map`, `GET /api/articles?query=...`, `GET /api/source/<id>` i
`GET /api/health`) jest lokalne.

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
`TRINITITE_EMBEDDING_MODEL` (domyślnie `nomic-embed-text`),
`TRINITITE_OLLAMA_NUM_CTX` (domyślnie `8192`) oraz `TRINITITE_OLLAMA_URL`
(domyślnie `http://127.0.0.1:11434`). Adres musi wskazywać na loopback; adapter
odrzuca zdalne adresy i przekierowania poza urządzenie.
Ścieżka danych konfigurowana jest przez `TRINITITE_DATA_DIR`.
Limity narzędzi na jedną odpowiedź można zmienić przez
`TRINITITE_MAX_TOOL_ROUNDS` (domyślnie `4`) i `TRINITITE_MAX_TOOL_CALLS`
(domyślnie `8`); obie wartości muszą być dodatnimi liczbami całkowitymi.
Limit wywołań obejmuje początkowe, obowiązkowe wyszukiwanie RAG.
Przykład: `TRINITITE_MAX_TOOL_ROUNDS=6 TRINITITE_MAX_TOOL_CALLS=12 make ui`.
Parametry wyszukiwania RAG można dostroić przez `TRINITITE_RAG_MIN_SIMILARITY`
(domyślnie `0.5`, zakres `-1`–`1`), `TRINITITE_RAG_MAX_RESULTS` (domyślnie
`5`), `TRINITITE_RAG_CHUNK_SIZE` (domyślnie `600`) i
`TRINITITE_RAG_CHUNK_OVERLAP` (domyślnie `120`, mniej niż rozmiar fragmentu).
Dla dużych zbiorów RAG najpierw wybiera leksykalnie pasujące fragmenty, a
następnie porównuje ich embeddingi; domyślny limit to 64 fragmenty
(`TRINITITE_RAG_CANDIDATE_COUNT`). Embeddingi są trwale buforowane w
`<TRINITITE_DATA_DIR>/govpl/.trinitite-rag/embeddings.sqlite3`, osobno dla
każdego modelu; ten sam plik przechowuje wyekstrahowany tekst i odświeża go po
zmianie źródła lub metadanych. Rozmiar partii embeddingów można zmienić przez
`TRINITITE_RAG_EMBED_BATCH_SIZE` (domyślnie `128`).
Maksymalny rozmiar odpowiedzi pobieranej przez `sync-gov` to domyślnie 30 MB;
można go zmienić dodatnią liczbą całkowitą w `TRINITITE_MAX_DOWNLOAD_MB`.
Odpowiedzi HTTP `403`, `404` i `526` są domyślnie ignorowane przy kodzie
zakończenia; można zmienić listę przez `TRINITITE_IGNORED_HTTP_STATUS_CODES`
(kody rozdzielone przecinkami).

`sync-gov` wykonuje jedną próbę pobrania. `--watch` ponawia ją co 300 sekund
domyślnie, dopóki proces działa (można uruchomić go w osobnym terminalu).
Jeśli łączność wróci tylko na krótko, synchronizacja może ją wykorzystać przy
kolejnej próbie; nie da się pobierać danych, gdy program nie działa albo
połączenie nie jest dostępne podczas próby. Pobieranie jest ograniczone do
adresów HTTP/HTTPS z jawnej listy źródeł; blokowane są jawne lokalne hosty,
niepubliczne adresy IP i niestandardowe porty. ETag/Last-Modified ograniczają
ponowne pobieranie, gdy serwer je obsługuje.

Lista pobieranych adresów znajduje się w `config/govpl_sources.txt`. Są to
materiały Rządowego Centrum Bezpieczeństwa, oficjalny poradnik bezpieczeństwa
oraz inne ręcznie dodane źródła zewnętrzne.
Pobrane pliki i metadane pozostają lokalnie w `data/govpl/`; dane nie są
automatycznie wysyłane dalej. Sprawdź warunki ponownego wykorzystania materiałów
przed dystrybucją aplikacji lub kopii tych plików.
