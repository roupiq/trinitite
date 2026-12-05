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

Nie rozszerzać MVP o mapy, nasłuchiwanie radia, głos ani aplikację mobilną,
zanim nie przejdą testy ACP i pracy offline.

## Uruchomienie szkieletu

Wymagany jest Python 3.10+, Ollama i model pobrany przed odłączeniem Internetu.
Zależność ACP instalowana jest jednorazowo w środowisku projektu:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
ollama pull llama3.2:latest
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

To połączenie jest działającym szkieletem, nie integracją z LLM: czat zwraca
pasujące fragmenty lokalnych plików `.txt`, `.md`, `.html` i `.htm`, a panel
źródeł pozwala je przeglądać. Mapa w UI pozostaje ilustracją, nie mapą OSM.
API (`POST /api/chat`, `GET /api/articles?query=...` i `GET /api/health`)
może później zostać podłączone do agenta; endpoint stanu zgłasza jawnie, że LLM
nie jest podłączony.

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

Konfiguracja modelu: `TRINITITE_MODEL` (domyślnie `llama3.2:latest`) oraz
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
