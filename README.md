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

Agent ACP korzysta z lokalnego Ollama i lokalnego wyszukiwania. Raport nie jest
zapisywany bez jednorazowej zgody operatora w kliencie ACP. Prototyp nie zastępuje
służb ratunkowych ani profesjonalnej porady.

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

## Pierwsze uruchomienie (Linux/WSL)

Po sklonowaniu repozytorium zainstaluj zależności systemowe, w tym Ollama,
pobierz model i uruchom interfejs:

```sh
make install-deps
make model
make map
make ui
```

`make install-deps` instaluje przez apt Python 3, `venv`, GNU Make i curl,
sprawdza wymóg Python 3.10+, pobiera i uruchamia oficjalny instalator Ollama
z `ollama.com`, a następnie tworzy `.venv` i instaluje projekt Python. Może
poprosić o hasło sudo. Jeśli Ollama jest już dostępna w `PATH`, jej instalacja
nie jest powtarzana. Komenda obsługuje Debian, Ubuntu i WSL z Ubuntu/Debian;
inne dystrybucje wymagają ręcznej instalacji tych zależności.

`make setup` tworzy lokalne środowisko `.venv`, `make model` pobiera model
`llama3.2:1b` (około 1,3 GB), a `make map` pobiera i buduje lokalną mapę OSM
Warszawy. `make build` buduje wheel w `dist/`, a `make test` uruchamia testy.
Ponowne pobranie z `make model` nie pobiera ponownie modelu już zainstalowanego
w Ollama. Jeśli jej serwer nie uruchamia
się automatycznie, uruchom `ollama serve` w osobnym terminalu. Inny model
można wskazać przez `make model MODEL=llama3.2:3b` lub zmienną
`TRINITITE_MODEL`. Można też wykonać kroki bez `make`:

```sh
bash scripts/setup.sh
bash scripts/download-model.sh
```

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
wyszukiwanie w `data/govpl/`; można wskazać inny katalog przez
`TRINITITE_DATA_DIR` lub opcję `--data-dir`. Serwer nasłuchuje wyłącznie na
loopback, a interfejs i API nie wymagają Internetu.

Interfejs używa lokalnego Ollama i pobranego modelu. Model najpierw
przeszukuje lokalne pliki `.txt`, `.md`, `.html` i `.htm`, a odpowiedzi oparte
na znalezionych fragmentach cytuje w panelu źródeł. Gdy baza nie ma pasujących
danych, model może odpowiedzieć z wiedzy ogólnej i jawnie zaznacza brak
lokalnych cytowań. Gdy Ollama lub model jest niedostępny, czat pokazuje jawny
błąd zamiast udawać odpowiedź modelu; lokalne wyszukiwanie plików nadal działa.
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
widoczna w panelu mapy. API (`POST /api/chat`, `POST /api/route`,
`GET /api/map`, `GET /api/articles?query=...` i `GET /api/health`) jest lokalne.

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

Konfiguracja modelu: `TRINITITE_MODEL` (domyślnie `llama3.2:1b`) oraz
`TRINITITE_OLLAMA_URL` (domyślnie `http://127.0.0.1:11434`). Adres musi wskazywać
na loopback; adapter odrzuca zdalne adresy i przekierowania poza urządzenie.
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
