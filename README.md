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

Agent ACP korzysta z lokalnego Ollama i wyszukiwania RAG po embeddingach
lokalnych źródeł. Raport nie jest zapisywany bez jednorazowej zgody operatora
w kliencie ACP. Prototyp nie zastępuje służb ratunkowych ani profesjonalnej porady.

## Podział pracy dla 3 osób

### Osoba 1 — agent, model lokalny i ACP

- Zaimplementowano adapter do lokalnego Ollama; połączenia są ograniczone do
  loopback, bez zdalnych endpointów.
- Zaimplementowano serwer ACP po stdio w `trinitite/acp_server.py`.
- Przygotowano przykład `~/.jetbrains/acp.json` w
  `config/acp.example.json`; należy podmienić ścieżki na lokalne.
- Zintegrowano narzędzia `search_knowledge` i `save_report`; zapis raportu
  wymaga każdorazowej zgody operatora.

### Osoba 2 — wiedza lokalna i cytowania

- Rozszerzać `trinitite/knowledge.py` o ekstrakcję tekstu z nowych formatów
  źródeł; obecny RAG indeksuje lokalne pliki tekstowe, HTML i PDF.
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

## Pierwsze uruchomienie (Linux/WSL)

Po sklonowaniu repozytorium zainstaluj zależności systemowe, w tym Ollama,
pobierz model i uruchom interfejs:

```sh
make install-deps
make model
make sync-gov
make map
make ui
```

`make install-deps` instaluje przez apt Python 3, `venv`, GNU Make i curl,
sprawdza wymóg Python 3.10+, pobiera i uruchamia oficjalny instalator Ollama
z `ollama.com`, a następnie tworzy `.venv` i instaluje projekt Python. Może
poprosić o hasło sudo. Jeśli Ollama jest już dostępna w `PATH`, jej instalacja
nie jest powtarzana. Komenda obsługuje Debian, Ubuntu, Mint i ich pochodne
zgłaszające zgodność przez `ID_LIKE`. W innych runtime'ach może pominąć instalację
systemową, jeśli wymagane narzędzia są już dostępne; w przeciwnym razie zależności
trzeba zainstalować w systemie hosta.

`make setup` tworzy lokalne środowisko `.venv`, `make model` pobiera model czatu
`llama3.2:1b` i embeddingów `nomic-embed-text`, a `make map` pobiera i buduje
lokalną mapę OSM Warszawy. `make build` buduje wheel w `dist/`, a `make test`
uruchamia testy. Ponowne pobranie z `make model` nie pobiera ponownie modeli już
zainstalowanych w Ollama. Inne modele można wskazać przez
`make model MODEL=qwen2.5:3b` albo zmienne `TRINITITE_MODEL` i
`TRINITITE_EMBEDDING_MODEL`. Jeśli serwer Ollama nie uruchamia się automatycznie,
uruchom `ollama serve` w osobnym terminalu. Można też wykonać kroki bez `make`:

```sh
bash scripts/setup.sh
bash scripts/download-model.sh
```

### Wybór modelu Ollama

Domyślnie pobierany jest `llama3.2:1b`. Dostępne są również gotowe cele dla
polskiego modelu Bielik:

```sh
make model-bielik-1.5b
make model-bielik-4.5b
make model-bielik-minitron-7b
make model-pllum
make model-pllum-tools
```

Używają odpowiednio [Bielik 1.5B Q8 (ok. 1,7 GB)](https://ollama.com/SpeakLeash/bielik-1.5b-v3.0-instruct)
i [Bielik 4.5B Q8 (ok. 5,1 GB)](https://ollama.com/SpeakLeash/bielik-4.5b-v3.0-instruct).
Dołączony [Bielik Minitron 7B Q4_K_M (ok. 4,5 GB)](https://ollama.com/SpeakLeash/bielik-minitron-7B-v3.0-instruct)
jest większy pod względem liczby parametrów, ale jego plik jest mniejszy i
Ollama oznacza go jako obsługujący narzędzia. Dla Bielika 1.5B i 4.5B Ollama
nie deklaruje obsługi narzędzi; aplikacja ponawia wtedy czat bez narzędzi.
Funkcje wymagające narzędzi, np. planowanie tras, pozostają dla nich
niedostępne, a UI informuje o tym ograniczeniu.

`make model-pllum` pobiera [PLLuM 8B](https://ollama.com/PRIHLOP/PLLuM:8b)
(ok. 16 GB). To wariant F16 i nie jest oznaczony w Ollama jako obsługujący
narzędzia. `make model-pllum-tools` pobiera społecznościowy
[PLLuM 12B](https://ollama.com/antoniprzybylik/pllum:12b) (ok. 25 GB), który
Ollama oznacza jako obsługujący narzędzia. To nie jest mały model; jego
zapotrzebowanie na pamięć jest znaczne.

Każdy z tych celów pobiera również domyślny model embeddingów
`nomic-embed-text`, wymagany do wyszukiwania RAG. Można go zmienić, np.:

```sh
make model-bielik-1.5b EMBEDDING_MODEL=nomic-embed-text
```

Jeśli ważniejszy jest mały rozmiar i obsługa narzędzi niż specjalizacja
wyłącznie w języku polskim, [Qwen2.5 3B](https://ollama.com/library/qwen2.5:3b)
to wielojęzyczny model o rozmiarze ok. 1,9 GB, oznaczony w Ollama jako
obsługujący narzędzia. Można go pobrać przez `make model MODEL=qwen2.5:3b`.
Nie jest to model dostrojony specjalnie do polskiego, więc jakość odpowiedzi
po polsku warto sprawdzić w swoim zastosowaniu.

Dowolny inny model dostępny w Ollama można pobrać przez `make model
MODEL=<tag>`, np. `make model MODEL=qwen2.5:3b`. Pobranie modelu nie zmienia
konfiguracji używanej przy uruchomieniu aplikacji: ustaw
`TRINITITE_MODEL=<tag>` na ten sam tag (np. w środowisku terminala), aby
aplikacja używała wybranego modelu. Domyślne wartości projektu pozostają
`llama3.2:1b` i `nomic-embed-text`.

Przykład uruchomienia z modelem PLLuM obsługującym narzędzia:

```sh
TRINITITE_MODEL=antoniprzybylik/pllum:12b make ui
```

Wariant Bielik Minitron można wybrać analogicznie, używając tagu
`SpeakLeash/bielik-minitron-7B-v3.0-instruct:Q4_K_M`.

`make sync-gov` pobiera lub odświeża adresy z `config/govpl_sources.txt` do
`data/govpl/`, skąd korzysta RAG. Uruchom je, gdy Internet jest dostępny; jeśli
pobranie się nie powiedzie, wcześniej pobrane kopie pozostają na dysku i można
uruchomić aplikację offline.

W WSL uruchamiaj polecenia z katalogu repozytorium wewnątrz dystrybucji Linux
i używaj Ollama dostępnej w tej samej dystrybucji. Jeśli Ollama działa po
stronie Windows, jej serwer musi być osiągalny z WSL pod adresem skonfigurowanym
dla aplikacji.

### Lokalny interfejs WWW (prototyp)

Uruchom interfejs wraz z lokalnym serwerem wyszukiwania:

```sh
python3 -m trinitite.ui_server
```

Otwórz `http://127.0.0.1:8000`. Serwer udostępnia pliki z `ui/` i lokalne
wyszukiwanie w `data/govpl/`. Zmienna `TRINITITE_DATA_DIR` wskazuje katalog
główny danych (źródła RAG są w jego podkatalogu `govpl`), a opcja `--data-dir`
pozwala wskazać bezpośrednio katalog źródeł. Serwer nasłuchuje wyłącznie na
loopback, a interfejs i API nie wymagają Internetu.

Interfejs i agent używają lokalnego Ollama. Pytanie oraz fragmenty z najwyższym
podobieństwem embeddingów w lokalnych plikach `.txt`, `.md`, `.html`, `.htm` i `.pdf`
trafiają do modelu czatu. Panel pokazuje wykorzystane fragmenty i cytowania.
Jeśli plik ma metadane pobrania z `gov.pl`, źródło zawiera także zweryfikowany
odnośnik do oryginalnej strony. Gdy baza nie ma pasujących danych, model może
odpowiedzieć z wiedzy ogólnej i jawnie zaznacza brak lokalnych cytowań. Gdy
Ollama lub któryś z modeli jest niedostępny, czat pokazuje jawny błąd; lokalne
wyszukiwanie tekstowe z panelu źródeł nadal działa.
Mapa i planowanie tras działają offline po pobraniu grafu OSM. `make map`
instaluje potrzebną zależność do pobierania danych, pobiera wyciąg OSM i zapisuje
gotowy graf w `data/osm/warsaw_drive.json.gz`. Konwersja używa strumieniowego
parsera i dyskowego indeksu SQLite, więc nie buduje całego grafu w pamięci RAM.
Uruchom ją raz, gdy Internet jest dostępny:

```sh
make map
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
widoczna w panelu mapy. API (`POST /api/chat`, `POST /api/route`, `GET /api/map`,
`GET /api/articles?query=...`, `GET /api/source/<id>` i `GET /api/health`) jest
lokalne. Link źródła otwiera gov.pl, gdy strona jest osiągalna, a w przeciwnym
razie serwuje zapisaną lokalnie kopię.

Jeśli Ollama nie uruchamia się automatycznie jako usługa, uruchom ją osobno
poleceniem `ollama serve`. JetBrains uruchamia agenta automatycznie po dodaniu
konfiguracji:

```sh
mkdir -p ~/.jetbrains
cp config/acp.example.json ~/.jetbrains/acp.json
```

Polecenie ACP pozostaje na pierwszym planie i komunikuje się przez stdin/stdout;
nie uruchamiaj go jako interaktywnego czatu. Zastąp ścieżki
`/absolute/path/to/project` absolutną ścieżką repozytorium. JetBrains uruchamia
agenta jako proces potomny i pokazuje go w AI Chat.

Pozostałe polecenia lokalne:

```sh
.venv/bin/python -m trinitite sync-gov
.venv/bin/python -m trinitite sync-gov --watch --interval 300
.venv/bin/python -m trinitite search "blackout"
.venv/bin/python -m trinitite ask "Co zrobić podczas długotrwałego braku prądu?"
.venv/bin/python -m trinitite report "Przykładowy raport operatora"
.venv/bin/python -m unittest discover -s tests
```

Konfiguracja modeli: `TRINITITE_MODEL` (domyślnie `llama3.2:1b`),
`TRINITITE_EMBEDDING_MODEL` (domyślnie `nomic-embed-text`) oraz
`TRINITITE_OLLAMA_URL` (domyślnie `http://127.0.0.1:11434`). Adres musi
wskazywać na loopback; adapter odrzuca zdalne adresy i przekierowania poza urządzenie.
Ścieżka danych konfigurowana jest przez `TRINITITE_DATA_DIR`.
Limity narzędzi na jedną odpowiedź można zmienić przez
`TRINITITE_MAX_TOOL_ROUNDS` (domyślnie `4`) i `TRINITITE_MAX_TOOL_CALLS`
(domyślnie `8`); obie wartości muszą być dodatnimi liczbami całkowitymi.
Limit wywołań obejmuje początkowe, obowiązkowe wyszukiwanie RAG.
Przykład: `TRINITITE_MAX_TOOL_ROUNDS=6 TRINITITE_MAX_TOOL_CALLS=12 make ui`.
Parametry wyszukiwania RAG można dostroić przez `TRINITITE_RAG_MIN_SIMILARITY`
(domyślnie `0.2`, zakres `-1`–`1`), `TRINITITE_RAG_MAX_RESULTS` (domyślnie
`5`), `TRINITITE_RAG_CHUNK_SIZE` (domyślnie `600`) i
`TRINITITE_RAG_CHUNK_OVERLAP` (domyślnie `120`, mniej niż rozmiar fragmentu).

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
