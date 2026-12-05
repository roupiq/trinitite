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

## Uruchomienie szkieletu

Wymagany jest Python 3.10+, Ollama i model pobrany przed odłączeniem Internetu.
Zależność ACP instalowana jest jednorazowo w środowisku projektu:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
mkdir -p data/models
curl -fL \
  'https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf?download=true' \
  -o data/models/qwen2.5-0.5b-instruct-q4_k_m.gguf
ollama create qwen2.5-0.5b-instruct -f Modelfile
```

### Lokalny interfejs WWW (prototyp)

Uruchom interfejs wraz z lokalnym serwerem wyszukiwania:

```sh
python3 -m trinitite.ui_server
```

Otwórz `http://127.0.0.1:8000`. Serwer udostępnia pliki z `ui/` i lokalne
wyszukiwanie w `data/govpl/`; można wskazać inny katalog przez
`TRINITITE_DATA_DIR` lub opcję `--data-dir`. Serwer nasłuchuje wyłącznie na
loopback, a interfejs i API nie wymagają Internetu.

Interfejs używa lokalnego Ollama i pobranego modelu GGUF. Model najpierw
przeszukuje lokalne pliki `.txt`, `.md`, `.html` i `.htm`, a odpowiedzi oparte
na znalezionych fragmentach cytuje w panelu źródeł. Gdy baza nie ma pasujących
danych, model może odpowiedzieć z wiedzy ogólnej i jawnie zaznacza brak
lokalnych cytowań. Utwórz model z `Modelfile` po pobraniu pliku GGUF. Gdy
Ollama/model jest niedostępny, czat jawnie wraca do trybu wyszukiwania. Mapa i planowanie tras
działają offline po pobraniu grafu OSM. Konwersja dużego pliku używa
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

Konfiguracja modelu: `TRINITITE_MODEL` (domyślnie `qwen2.5-0.5b-instruct`) oraz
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
