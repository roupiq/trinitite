const conversation = document.querySelector("#conversation");
const input = document.querySelector("#chat-input");
const form = document.querySelector("#chat-form");
const sourceList = document.querySelector("#source-list");
const filter = document.querySelector("#article-filter");
const articleTitle = document.querySelector("#article-title");
const articleExcerpt = document.querySelector("#article-excerpt");
const articleSource = document.querySelector("#article-source");
const articleOpen = document.querySelector("#article-open");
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
let routeSource;
let routeLayersReady = false;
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
  articleOpen.disabled = !article.id;
  articleOpen.onclick = () => {
    if (!article.id) return;
    const sourcePath = article.id.split("/").map(encodeURIComponent).join("/");
    window.open(`/api/source/${sourcePath}`, "_blank", "noopener");
  };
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

function setModelStatus(connected, model = activeModel, error = null) {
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
    : error || "Local search connected · Ollama model unavailable";
}

function initializeOsmMap() {
  const mapStatus = document.querySelector("#map-status");
  mapStatus.textContent = "Loading local OpenFreeMap vector tiles…";
  osmMap = new maplibregl.Map({
    container: mapElement,
    style: new URL("/map-style.json", window.location.href).href,
    center: [DEFAULT_MAP_CENTER[1], DEFAULT_MAP_CENTER[0]],
    zoom: DEFAULT_MAP_ZOOM,
    minZoom: 8,
    maxZoom: 16,
    attributionControl: false,
    maxPitch: 0,
  });
  osmMap.on("load", () => {
    addRouteLayers();
    updateMapScale();
    if (pendingRoute) renderRoute(pendingRoute);
  });
  osmMap.on("idle", () => {
    if (mapTilesLoaded || osmMap.queryRenderedFeatures().length === 0) return;
    mapTilesLoaded = true;
    mapStatus.textContent = "OpenFreeMap Liberty · local offline vector map";
  });
  osmMap.on("error", ({ error }) => {
    if (mapTilesLoaded) return;
    mapStatus.textContent = `Offline map unavailable: ${error?.message || "Local tile request failed."}`;
  });
  osmMap.on("zoomend", updateMapScale);
}

function updateMapScale() {
  const zoom = osmMap ? osmMap.getZoom().toFixed(1) : "—";
  mapScale.textContent = `Offline OpenFreeMap · zoom ${zoom}`;
}

function addRouteLayers() {
  if (!osmMap || !osmMap.isStyleLoaded() || osmMap.getSource("planned-route")) return;
  const emptyFeatureCollection = { type: "FeatureCollection", features: [] };
  osmMap.addSource("planned-route", {
    type: "geojson",
    data: emptyFeatureCollection,
  });
  routeSource = osmMap.getSource("planned-route");
  const firstSymbolLayer = osmMap.getStyle().layers.find((layer) => layer.type === "symbol")?.id;
  osmMap.addLayer({
    id: "planned-route-casing",
    type: "line",
    source: "planned-route",
    layout: {
      "line-cap": "round",
      "line-join": "round",
    },
    paint: {
      "line-color": "#fff",
      "line-width": 9,
      "line-opacity": 0.95,
    },
  }, firstSymbolLayer);
  osmMap.addLayer({
    id: "planned-route-line",
    type: "line",
    source: "planned-route",
    layout: {
      "line-cap": "round",
      "line-join": "round",
    },
    paint: {
      "line-color": "#307ac2",
      "line-width": 5,
      "line-opacity": 1,
    },
  }, firstSymbolLayer);
  osmMap.addLayer({
    id: "planned-route-endpoints",
    type: "circle",
    source: "planned-route",
    filter: ["==", ["geometry-type"], "Point"],
    paint: {
      "circle-radius": 7,
      "circle-color": ["match", ["get", "kind"], "start", "#278456", "#d75243"],
      "circle-stroke-color": "#fff",
      "circle-stroke-width": 2,
    },
  }, firstSymbolLayer);
  routeLayersReady = true;
}

document.querySelectorAll(".map-zoom-controls button").forEach((button) => {
  button.addEventListener("click", () => {
    if (!osmMap) return;
    if (button.dataset.mapAction === "reset") {
      osmMap.jumpTo({
        center: [DEFAULT_MAP_CENTER[1], DEFAULT_MAP_CENTER[0]],
        zoom: DEFAULT_MAP_ZOOM,
        bearing: 0,
        pitch: 0,
      });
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
  window.requestAnimationFrame(() => osmMap?.resize());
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
  if (!osmMap || !routeLayersReady) {
    pendingRoute = route;
    renderRouteDetails(route);
    return;
  }
  pendingRoute = null;
  const coordinates = (route.coordinates || []).map(([latitude, longitude]) => [
    longitude,
    latitude,
  ]);
  const features = [];
  if (coordinates.length >= 2) {
    features.push({
      type: "Feature",
      properties: {},
      geometry: { type: "LineString", coordinates },
    });
    features.push(
      {
        type: "Feature",
        properties: { kind: "start" },
        geometry: { type: "Point", coordinates: coordinates[0] },
      },
      {
        type: "Feature",
        properties: { kind: "end" },
        geometry: { type: "Point", coordinates: coordinates.at(-1) },
      },
    );
    routeSource.setData({ type: "FeatureCollection", features });
    const bounds = coordinates.reduce(
      (result, coordinate) => result.extend(coordinate),
      new maplibregl.LngLatBounds(coordinates[0], coordinates[0]),
    );
    osmMap.fitBounds(bounds, { padding: 48, maxZoom: 16 });
  } else {
    routeSource.setData({ type: "FeatureCollection", features });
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

function appendInlineMarkdown(container, text) {
  const pattern = /(`[^`]+`|\*\*[^*]+\*\*|__[^_]+__|\[[^\]]+\]\([^)]+\)|~~[^~]+~~|\*[^*]+\*|_[^_]+_)/g;
  let position = 0;
  let match;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > position) {
      container.append(document.createTextNode(text.slice(position, match.index)));
    }

    const token = match[0];
    if (token.startsWith("`") && token.endsWith("`")) {
      const code = document.createElement("code");
      code.textContent = token.slice(1, -1);
      container.append(code);
    } else if ((token.startsWith("**") && token.endsWith("**")) ||
               (token.startsWith("__") && token.endsWith("__"))) {
      const strong = document.createElement("strong");
      appendInlineMarkdown(strong, token.slice(2, -2));
      container.append(strong);
    } else if ((token.startsWith("~~") && token.endsWith("~~"))) {
      const del = document.createElement("del");
      appendInlineMarkdown(del, token.slice(2, -2));
      container.append(del);
    } else if (token.startsWith("[") && token.includes("](")) {
      const linkMatch = token.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
      if (linkMatch) {
        const link = document.createElement("a");
        link.textContent = linkMatch[1];
        const href = linkMatch[2].trim();
        if (/^(https?:\/\/|mailto:)/i.test(href)) {
          link.href = href;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          container.append(link);
        } else {
          container.append(document.createTextNode(linkMatch[1]));
        }
      } else {
        container.append(document.createTextNode(token));
      }
    } else {
      const emphasis = document.createElement(token.startsWith("*") ? "em" : "em");
      appendInlineMarkdown(emphasis, token.slice(1, -1));
      container.append(emphasis);
    }
    position = pattern.lastIndex;
  }

  if (position < text.length) {
    container.append(document.createTextNode(text.slice(position)));
  }
}

function renderAssistantMarkdown(container, markdown) {
  const normalized = String(markdown ?? "").replace(/\r\n?/g, "\n");
  const lines = normalized.split("\n");
  let index = 0;

  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) {
      index += 1;
      continue;
    }

    const fence = line.match(/^```(?:([\w-]+))?\s*$/);
    if (fence) {
      const codeLines = [];
      index += 1;
      while (index < lines.length && !/^```\s*$/.test(lines[index])) {
        codeLines.push(lines[index]);
        index += 1;
      }
      if (index < lines.length) index += 1;
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      if (fence[1]) code.dataset.language = fence[1];
      code.textContent = codeLines.join("\n");
      pre.append(code);
      container.append(pre);
      continue;
    }

    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    if (heading) {
      const element = document.createElement(`h${heading[1].length}`);
      appendInlineMarkdown(element, heading[2]);
      container.append(element);
      index += 1;
      continue;
    }

    if (/^([-*_])(?:\s*\1){2,}\s*$/.test(line)) {
      container.append(document.createElement("hr"));
      index += 1;
      continue;
    }

    const unordered = line.match(/^\s*[-+*]\s+(.+)$/);
    if (unordered) {
      const list = document.createElement("ul");
      while (index < lines.length) {
        const item = lines[index].match(/^\s*[-+*]\s+(.+)$/);
        if (!item) break;
        const li = document.createElement("li");
        appendInlineMarkdown(li, item[1]);
        list.append(li);
        index += 1;
      }
      container.append(list);
      continue;
    }

    const ordered = line.match(/^\s*\d+[.)]\s+(.+)$/);
    if (ordered) {
      const list = document.createElement("ol");
      while (index < lines.length) {
        const item = lines[index].match(/^\s*\d+[.)]\s+(.+)$/);
        if (!item) break;
        const li = document.createElement("li");
        appendInlineMarkdown(li, item[1]);
        list.append(li);
        index += 1;
      }
      container.append(list);
      continue;
    }

    if (/^>\s?/.test(line)) {
      const quote = document.createElement("blockquote");
      const quoteLines = [];
      while (index < lines.length) {
        const quoteMatch = lines[index].match(/^>\s?(.*)$/);
        if (!quoteMatch) break;
        quoteLines.push(quoteMatch[1]);
        index += 1;
      }
      quoteLines.forEach((quoteLine, quoteIndex) => {
        appendInlineMarkdown(quote, quoteLine);
        if (quoteIndex < quoteLines.length - 1) quote.append(document.createElement("br"));
      });
      container.append(quote);
      continue;
    }

    const paragraphLines = [];
    while (index < lines.length && lines[index].trim()) {
      if (/^(#{1,6})\s|^```|^\s*[-+*]\s+|^\s*\d+[.)]\s+|^>\s?|^([-*_])(?:\s*\1){2,}\s*$/.test(lines[index])) {
        break;
      }
      paragraphLines.push(lines[index]);
      index += 1;
    }
    if (paragraphLines.length) {
      const paragraph = document.createElement("p");
      paragraphLines.forEach((paragraphLine, paragraphIndex) => {
        appendInlineMarkdown(paragraph, paragraphLine);
        if (paragraphIndex < paragraphLines.length - 1) {
          paragraph.append(document.createElement("br"));
        }
      });
      container.append(paragraph);
    }
  }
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

  const body = document.createElement(role === "user" ? "div" : "div");
  if (role === "user") {
    body.className = "message-bubble";
    body.textContent = String(text ?? "");
  } else {
    body.className = "answer-content";
    renderAssistantMarkdown(body, text);
  }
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
      setModelStatus(true, activeModel);
    } else if (response.mode === "local-search") {
      setModelStatus(false, activeModel);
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
    setModelStatus(
      health.model_available,
      health.model || "qwen3:1.7b",
      health.error,
    );
  })
  .catch(() => {
    setModelStatus(false);
    backendStatus.textContent = "Local backend unavailable";
  });

initializeOsmMap();
