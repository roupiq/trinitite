const conversation = document.querySelector("#conversation");
const input = document.querySelector("#chat-input");
const form = document.querySelector("#chat-form");
const sourceList = document.querySelector("#source-list");
const filter = document.querySelector("#article-filter");
const articleTitle = document.querySelector("#article-title");
const articleExcerpt = document.querySelector("#article-excerpt");
const articleSource = document.querySelector("#article-source");
const sourceCount = document.querySelector("#source-count");
const backendStatus = document.querySelector("#backend-status");
const modelBadge = document.querySelector("#model-badge");
const modelCaption = document.querySelector("#model-caption");
const mapElement = document.querySelector("#osm-map");
const mapPanel = document.querySelector(".map-panel");
const mapExpand = document.querySelector(".map-expand");
const mapScale = document.querySelector("#map-scale");
const routeDetails = document.querySelector("#route-details");
let articles = [];
let searchTimer;
let activeModel = "qwen3:1.7b";
let osmMap;
let tileLayer;
let routeLayer;
let routeRenderer;
let pendingRoute;
const DEFAULT_MAP_CENTER = [52.2297, 21.0122];
const DEFAULT_MAP_ZOOM = 12;
let mapTilesLoaded = false;

async function requestJson(path, options) {
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || `Request failed (${response.status})`);
  return payload;
}

function showArticle(article) {
  articleTitle.textContent = article.section || article.title;
  articleExcerpt.textContent = article.text;
  articleSource.textContent = article.source;
  sourceList.querySelectorAll(".source-card").forEach((card) => {
    card.classList.toggle("selected", card.dataset.article === article.id);
  });
}

function renderArticles(matches) {
  articles = matches;
  sourceList.replaceChildren();
  sourceCount.textContent = String(matches.length);
  if (!matches.length) {
    const empty = document.createElement("p");
    empty.className = "source-empty";
    empty.textContent = filter.value.trim()
      ? "No matching local articles."
      : "Search results will appear here after you ask a question.";
    sourceList.append(empty);
    return;
  }

  for (const article of matches) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "source-card";
    card.dataset.article = article.id;

    const type = document.createElement("span");
    type.className = "source-type";
    type.textContent = "LOCAL FILE";
    const title = document.createElement("span");
    title.className = "source-title";
    title.textContent = article.section || article.title;
    const meta = document.createElement("span");
    meta.className = "source-meta";
    meta.textContent = article.source;
    const matched = document.createElement("span");
    matched.className = "source-match";
    matched.textContent = "MATCHED LOCAL PASSAGE ↗";
    card.append(type, title, meta, matched);
    card.addEventListener("click", () => showArticle(article));
    sourceList.append(card);
  }
  showArticle(matches[0]);
}

function setModelStatus(connected, model = "Qwen2.5") {
  activeModel = model;
  modelBadge.replaceChildren();
  const badgeDot = document.createElement("span");
  modelBadge.append(document.createTextNode(
    connected ? ` ${model} · LOCAL MODEL` : " LOCAL SEARCH · NO LLM"
  ));
  modelBadge.prepend(badgeDot);
  modelCaption.replaceChildren();
  const dot = document.createElement("span");
  dot.className = "tiny-dot";
  modelCaption.append(dot, document.createTextNode(
    connected ? ` ${model} · source-grounded` : " Local search · model unavailable"
  ));
  backendStatus.textContent = connected
    ? `Local model connected · ${model}`
    : "Local search connected · Ollama model unavailable";
}

function initializeOsmMap() {
  const mapStatus = document.querySelector("#map-status");
  mapStatus.textContent = "Loading local OpenStreetMap tiles…";
  osmMap = L.map(mapElement, {
    center: DEFAULT_MAP_CENTER,
    zoom: DEFAULT_MAP_ZOOM,
    minZoom: 8,
    maxZoom: 16,
    zoomSnap: 1,
    zoomDelta: 1,
    wheelPxPerZoomLevel: 60,
    preferCanvas: true,
    zoomControl: false,
    attributionControl: false,
  });
  osmMap.createPane("routePane");
  osmMap.getPane("routePane").style.zIndex = "450";
  routeRenderer = L.canvas({ pane: "routePane" });
  routeLayer = L.layerGroup().addTo(osmMap);
  tileLayer = L.tileLayer("/tiles/{z}/{x}/{y}.webp", {
    minZoom: 8,
    maxZoom: 16,
    updateWhenIdle: true,
    keepBuffer: 2,
    attribution: "© OpenStreetMap contributors",
  });
  tileLayer.on("tileload", () => {
    mapTilesLoaded = true;
    mapStatus.textContent = "OpenStreetMap · local offline tiles";
    updateMapScale();
  });
  tileLayer.on("tileerror", () => {
    if (mapTilesLoaded) return;
    mapStatus.textContent =
      "Offline tiles unavailable · build data/osm/warsaw.mbtiles";
  });
  osmMap.on("zoomend", updateMapScale);
  tileLayer.addTo(osmMap);
  osmMap.setView(DEFAULT_MAP_CENTER, DEFAULT_MAP_ZOOM);

  if (pendingRoute) {
    const route = pendingRoute;
    pendingRoute = null;
    renderRoute(route);
  }
}

function updateMapScale() {
  const zoom = osmMap ? osmMap.getZoom().toFixed(1) : "—";
  mapScale.textContent = `Offline OpenStreetMap · zoom ${zoom}`;
}

document.querySelectorAll(".map-zoom-controls button").forEach((button) => {
  button.addEventListener("click", () => {
    if (!osmMap) return;
    if (button.dataset.mapAction === "reset") {
      osmMap.setView(DEFAULT_MAP_CENTER, DEFAULT_MAP_ZOOM);
    } else if (button.dataset.mapAction === "zoom-in") {
      osmMap.zoomIn();
    } else {
      osmMap.zoomOut();
    }
  });
});

function updateMapFullscreenState() {
  const isFullscreen =
    document.fullscreenElement === mapPanel ||
    mapPanel.classList.contains("map-fullscreen");
  mapExpand.setAttribute("aria-label", isFullscreen ? "Exit full screen" : "Expand map");
  mapExpand.title = isFullscreen ? "Exit full screen" : "Expand map";
  mapExpand.setAttribute("aria-pressed", String(isFullscreen));
  window.requestAnimationFrame(() => osmMap?.invalidateSize({ pan: false }));
}

mapExpand.addEventListener("click", async () => {
  try {
    if (document.fullscreenElement === mapPanel) {
      await document.exitFullscreen();
    } else if (mapPanel.classList.contains("map-fullscreen")) {
      mapPanel.classList.remove("map-fullscreen");
      updateMapFullscreenState();
    } else if (document.fullscreenEnabled && mapPanel.requestFullscreen) {
      await mapPanel.requestFullscreen();
    } else {
      mapPanel.classList.add("map-fullscreen");
      updateMapFullscreenState();
    }
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    document.querySelector("#map-status").textContent =
      `Full-screen mode unavailable: ${message}`;
  }
});

document.addEventListener("fullscreenchange", updateMapFullscreenState);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && mapPanel.classList.contains("map-fullscreen")) {
    mapPanel.classList.remove("map-fullscreen");
    updateMapFullscreenState();
  }
});

function renderRoute(route) {
  if (!osmMap || !routeLayer) {
    pendingRoute = route;
    renderRouteDetails(route);
    return;
  }
  pendingRoute = null;
  routeLayer.clearLayers();
  const coordinates = route.coordinates;
  if (coordinates?.length) {
    L.polyline(coordinates, {
      color: "#fff",
      weight: 9,
      opacity: 0.95,
      lineCap: "round",
      lineJoin: "round",
      interactive: false,
      renderer: routeRenderer,
    }).addTo(routeLayer);
    L.polyline(coordinates, {
      color: "#307ac2",
      weight: 5,
      opacity: 1,
      lineCap: "round",
      lineJoin: "round",
      interactive: false,
      renderer: routeRenderer,
    }).addTo(routeLayer);
    L.circleMarker(coordinates[0], {
      radius: 7,
      color: "#fff",
      weight: 2,
      fillColor: "#278456",
      fillOpacity: 1,
      renderer: routeRenderer,
    }).addTo(routeLayer);
    L.circleMarker(coordinates[coordinates.length - 1], {
      radius: 7,
      color: "#fff",
      weight: 2,
      fillColor: "#d75243",
      fillOpacity: 1,
      renderer: routeRenderer,
    }).addTo(routeLayer);
    osmMap.fitBounds(L.polyline(coordinates).getBounds(), {
      padding: [48, 48],
      maxZoom: 16,
    });
  }
  renderRouteDetails(route);
}

function renderRouteDetails(route) {
  routeDetails.replaceChildren();
  routeDetails.hidden = false;
  const summary = document.createElement("strong");
  summary.textContent =
    `${route.origin} → ${route.destination} · ${route.distance_km} km · about ${route.estimated_minutes} min`;
  const estimate = document.createElement("p");
  estimate.textContent = route.estimate_note;
  const roads = document.createElement("p");
  roads.textContent = route.steps.map((step) => `${step.road} (${step.distance_km} km)`).join(" → ");
  routeDetails.append(summary, estimate, roads);
}

function appendMessage(role, text, matches = [], mode = "local-search") {
  const message = document.createElement("div");
  message.className = `message ${role === "user" ? "user-message" : "assistant-message"}`;
  const avatar = document.createElement("div");
  avatar.className = `avatar ${role === "user" ? "user-avatar" : "assistant-avatar"}`;
  avatar.textContent = role === "user" ? "OP" : "⌕";

  const content = document.createElement("div");
  const meta = document.createElement("div");
  meta.className = "message-meta";
  meta.textContent = role === "user"
    ? "YOU · NOW"
    : mode === "local-llm"
      ? `LOCAL ${activeModel.toUpperCase()} · SOURCE-GROUNDED`
      : mode === "local-tools"
        ? "LOCAL OFFLINE MAP"
        : "LOCAL SEARCH · NO LLM";
  content.append(meta);

  const body = document.createElement(role === "user" ? "div" : "p");
  if (role === "user") body.className = "message-bubble";
  body.textContent = text;
  content.append(body);

  if (role === "assistant" && matches.length) {
    const citations = document.createElement("div");
    citations.className = "citation-row";
    matches.forEach((article, index) => {
      const citation = document.createElement("button");
      citation.type = "button";
      citation.className = "citation";
      citation.textContent = `[S${index + 1}] ${article.section || article.title} ↗`;
      citation.addEventListener("click", () => showArticle(article));
      citations.append(citation);
    });
    content.append(citations);
  }
  if (role === "assistant") {
    const note = document.createElement("div");
    note.className = "answer-note";
    note.textContent =
      mode === "local-llm"
        ? "ⓘ Generated locally from matched local passages."
        : mode === "local-tools"
          ? "ⓘ Calculated locally with offline map data."
          : "ⓘ Search excerpts only; the local model is not connected.";
    content.append(note);
  }
  message.append(avatar, content);
  conversation.append(message);
  conversation.scrollTop = conversation.scrollHeight;
}

async function searchArticles(query) {
  const params = new URLSearchParams({ query });
  const response = await requestJson(`/api/articles?${params}`);
  renderArticles(response.articles);
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = input.value.trim();
  if (!text) return;
  appendMessage("user", text);
  input.value = "";
  const sendButton = form.querySelector(".send-button");
  sendButton.disabled = true;
  try {
    const response = await requestJson("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text }),
    });
    if (response.mode === "local-llm") {
      setModelStatus(true);
    } else if (response.mode === "local-search") {
      setModelStatus(false);
    }
    if (response.routes?.length) renderRoute(response.routes[response.routes.length - 1]);
    renderArticles(response.articles);
    appendMessage(
      "assistant",
      response.answer,
      response.articles,
      response.mode
    );
  } catch (error) {
    appendMessage("assistant", `Local backend error: ${error.message}`);
  } finally {
    sendButton.disabled = false;
    input.focus();
  }
});

document.querySelectorAll(".prompt-chip").forEach((button) => {
  button.addEventListener("click", () => {
    input.value = button.dataset.prompt;
    input.focus();
  });
});

document.querySelector("#new-chat").addEventListener("click", () => {
  conversation.replaceChildren();
  const empty = document.createElement("div");
  empty.className = "empty-conversation";
  const icon = document.createElement("span");
  icon.textContent = "✳";
  const heading = document.createElement("strong");
  heading.textContent = "Ask the local assistant";
  const description = document.createElement("p");
  description.textContent = "Your question is answered from matching passages in files stored on this device.";
  empty.append(icon, heading, description);
  conversation.append(empty);
  input.focus();
});

filter.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    const query = filter.value.trim();
    if (!query) {
      renderArticles([]);
      return;
    }
    searchArticles(query).catch((error) => {
      renderArticles([]);
      backendStatus.textContent = `Search failed: ${error.message}`;
    });
  }, 180);
});

document.querySelector("#route-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const origin = document.querySelector("#route-origin").value.trim();
  const destination = document.querySelector("#route-destination").value.trim();
  const avoidRoads = document.querySelector("#route-avoid-roads").value
    .split(",")
    .map((road) => road.trim())
    .filter(Boolean);
  const button = event.currentTarget.querySelector("button[type='submit']");
  button.disabled = true;
  routeDetails.hidden = false;
  routeDetails.textContent = "Calculating offline route…";
  try {
    const response = await requestJson("/api/route", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ origin, destination, avoid_roads: avoidRoads }),
    });
    renderRoute(response.route);
  } catch (error) {
    routeDetails.textContent = `Route unavailable: ${error.message}`;
  } finally {
    button.disabled = false;
  }
});

requestJson("/api/health")
  .then((health) => {
    setModelStatus(health.llm_connected, health.model || "Qwen2.5");
  })
  .catch(() => {
    setModelStatus(false);
    backendStatus.textContent = "Local backend unavailable";
  });

initializeOsmMap();
