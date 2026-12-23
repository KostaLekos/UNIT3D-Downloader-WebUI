const form = document.getElementById("query-form");
const status = document.getElementById("status");
const result = document.getElementById("result");
const options = document.getElementById("options");
const submitButton = document.getElementById("submit-button");
const queryIdInput = document.getElementById("query-id");
const requestButtons = document.getElementById("request-buttons");
const searchButtons = document.getElementById("search-buttons");
const sidebarSearchForm = document.getElementById("sidebar-search-form");
const sidebarSearchInput = document.getElementById("sidebar-search-input");
const seerrRequestedTvIds = new Set();
const clearSidebarSearchButton = document.getElementById("clear-sidebar-search");
let currentQueryId = "";

const otherSourcesContent = document.getElementById("other-sources-content");
const otherSourcesPagers = [
  document.getElementById("other-sources-pager-top"),
  document.getElementById("other-sources-pager-bottom")
];
const refreshOtherSourcesButton = document.getElementById("refresh-other-sources");

const PAGE_LENGTHS = [
  { label: "10", value: 10 },
  { label: "50", value: 50 },
  { label: "100", value: 100 },
  { label: "All", value: "all" }
];

let otherSourcesPageLength = 10;
let otherSourcesFirstRow = 0;
let otherSourcesRows = [];
let otherSourcesTotal = 0;
let otherSourcesRequest = 0;

function otherSourcesTmdbId() {
  const match = currentQueryId.match(/^[12]\.(\d+)$/);
  return match ? match[1] : "0";
}

clearSidebarSearchButton.addEventListener("click", () => {
  sidebarSearchInput.value = "";
  searchButtons.replaceChildren();
  sidebarSearchInput.focus();
});

function refreshSeerrRequestButtons() {
  for (const button of options.querySelectorAll("[data-seerr-tmdb-id]")) {
    const isRequested = seerrRequestedTvIds.has(button.dataset.seerrTmdbId);
    button.disabled = isRequested;
    button.textContent = isRequested ? "Already in Seerr requests" : "Add to Seerr";
  }
}

const toggleGroup = document.createElement("div");
toggleGroup.style.cssText = [
  "display:flex",
  "flex-wrap:wrap",
  "align-items:center",
  "gap:.65rem 1.25rem",
  "margin:.75rem 0",
  "padding:.7rem .85rem",
  "border:1px solid #3a3a3a",
  "border-radius:8px",
  "background:#202124"
].join(";");

function makeToggle(labelText, id) {
  const label = document.createElement("label");
  label.style.cssText =
    "display:inline-flex;align-items:center;gap:.5rem;cursor:pointer;white-space:nowrap;";

  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.id = id;
  checkbox.checked = true;
  checkbox.style.cssText = "width:1rem;height:1rem;margin:0;accent-color:#7c6cff;";

  label.append(checkbox, labelText);
  toggleGroup.appendChild(label);
  return checkbox;
}

const showToggle = makeToggle("Is show", "query-is-show");
const animeToggle = makeToggle(
  "Treat as anime",
  "query-anime-toggle"
);

form.insertBefore(toggleGroup, submitButton);

function hasExplicitMediaPrefix(value) {
  const query = value.trim();
  return /^[12]\.\d+$/.test(query) ||
    /\/torrents\/similar\/[12]\.\d+(?:[/?#]|$)/i.test(query);
}

function updateShowToggleFromQuery() {
  const query = queryIdInput.value.trim();

  if (/^1\.\d+$/.test(query) ||
      /\/torrents\/similar\/1\.\d+(?:[/?#]|$)/i.test(query)) {
    showToggle.checked = false;
    showToggle.disabled = true;
    return;
  }

  if (/^2\.\d+$/.test(query) ||
      /\/torrents\/similar\/2\.\d+(?:[/?#]|$)/i.test(query)) {
    showToggle.checked = true;
    showToggle.disabled = true;
    return;
  }

  showToggle.disabled = false;
}

queryIdInput.addEventListener("input", updateShowToggleFromQuery);

function sendQueryToMain(query) {
  const value = String(query || "").trim();
  if (!value) return;

  queryIdInput.value = value;
  form.requestSubmit();
}

sidebarSearchForm.addEventListener("submit", async (event) => {
  event.preventDefault();

  const query = sidebarSearchInput.value.trim();
  if (!query) return;

  searchButtons.replaceChildren();

  const status = document.createElement("p");
  status.textContent = "Searching TMDB…";
  searchButtons.appendChild(status);

  try {
    const response = await fetch(`/tmdb-search?q=${encodeURIComponent(query)}`);
    const data = await response.json();
    console.log("First Seerr request:", data.requests?.[0]);

    if (!response.ok) {
      throw new Error(data.error || "TMDB search failed.");
    }

    searchButtons.replaceChildren();

    if (!data.results?.length) {
      const empty = document.createElement("p");
      empty.textContent = "No matching movies or shows found.";
      searchButtons.appendChild(empty);
      return;
    }

    for (const item of data.results) {
      const resultRow = document.createElement("div");
      resultRow.className = "tmdb-search-result";

      const button = document.createElement("button");
      button.type = "button";
      button.className = "tmdb-title-button";

      const year = item.date ? ` (${item.date.slice(0, 4)})` : "";
      const kind = item.type === "movie" ? "Movie" : "Show";
      button.textContent = `${item.title || "Untitled"}${year} · ${kind}`;

      button.addEventListener("click", () => {
        const prefix = item.type === "movie" ? "1" : "2";
        sendQueryToMain(`${prefix}.${item.id}`);
      });

      const addButton = document.createElement("button");
      addButton.type = "button";
      addButton.className = "tmdb-add-button";
      addButton.textContent = "Add to Seerr";

      const mediaType = item.type === "movie" ? "movie" : "tv";
      const tmdbId = String(item.id);

      if (mediaType === "tv" && seerrRequestedTvIds.has(tmdbId)) {
        addButton.disabled = true;
        addButton.textContent = "Already in Seerr requests";
      }

      addButton.addEventListener("click", async () => {
        addButton.disabled = true;
        addButton.textContent = "Adding…";
        status.textContent = `Adding ${kind.toLowerCase()} to Seerr…`;

        try {
          const response = await fetch("/seerr-request", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ mediaType, tmdbId })
          });

          const message = await response.text();

          if (!response.ok) {
            throw new Error(message || `Could not add the ${kind.toLowerCase()} to Seerr.`);
          }

          if (mediaType === "tv") {
            seerrRequestedTvIds.add(tmdbId);
          }

          addButton.textContent = "Already in Seerr requests";
          status.textContent = message || `${kind} added to Seerr.`;
          await loadSeerrRequests();
        } catch (error) {
          addButton.disabled = false;
          addButton.textContent = "Add to Seerr";
          status.textContent = error.message || `Could not add the ${kind.toLowerCase()} to Seerr.`;
        }
      });

      resultRow.append(button, addButton);
      searchButtons.appendChild(resultRow);
    }
  } catch (error) {
    searchButtons.replaceChildren();

    const message = document.createElement("p");
    message.textContent = error.message || "TMDB search failed.";
    searchButtons.appendChild(message);
  }
});

function renderQueryButtons(container, items) {
  container.replaceChildren();

  for (const item of items) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = item.label;
    button.addEventListener("click", () => sendQueryToMain(item.query));
    container.appendChild(button);
  }
}

async function loadSeerrRequests() {
  requestButtons.replaceChildren();

  const status = document.createElement("p");
  status.textContent = "Loading requests…";
  requestButtons.appendChild(status);

  try {
    const response = await fetch("/seerr-requests");
    const data = await response.json();

    if (!response.ok) {
      throw new Error(data.error || "Could not load requests.");
    }

    requestButtons.replaceChildren();

    const usableRequests = (data.requests || []).filter((request) => {
      const media = request.media || {};
      const mediaType = media.mediaType || request.mediaType || request.type;
      return request.id && media.tmdbId && ["movie", "tv"].includes(mediaType);
    });

    seerrRequestedTvIds.clear();
    for (const request of usableRequests) {
      const media = request.media || {};
      const mediaType = media.mediaType || request.mediaType || request.type;
      const tmdbId = media.tmdbId || request.tmdbId;

      if (mediaType === "tv" && tmdbId != null) {
        seerrRequestedTvIds.add(String(tmdbId));
      }
    }
    refreshSeerrRequestButtons();

    if (!usableRequests.length) {
      status.textContent = "No usable movie or show requests found.";
      requestButtons.appendChild(status);
      return;
    }

    const list = document.createElement("div");
    list.className = "seerr-request-list";

    for (const request of usableRequests) {
      const media = request.media || {};
      const mediaType = media.mediaType || request.mediaType || request.type;
      const title =
        media.title ||
        media.name ||
        request.title ||
        request.name ||
        `TMDB ${media.tmdbId || request.tmdbId || "unknown"}`;

      const row = document.createElement("div");
      row.className = "seerr-request-row";

      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.className = "seerr-request-checkbox";
      checkbox.value = String(request.id);
      checkbox.setAttribute("aria-label", `Select ${title} for removal`);

      const queryButton = document.createElement("button");
      queryButton.type = "button";
      queryButton.textContent =
        `${title} · ${mediaType === "movie" ? "Movie" : "Show"}`;
      queryButton.addEventListener("click", () => {
        const prefix = mediaType === "movie" ? "1" : "2";
        sendQueryToMain(`${prefix}.${media.tmdbId}`);
      });

      row.append(checkbox, queryButton);
      list.appendChild(row);
    }

    const removeButton = document.createElement("button");
    removeButton.type = "button";
    removeButton.textContent = "Remove selected from Seerr";
    removeButton.disabled = true;

    list.addEventListener("change", () => {
      removeButton.disabled =
        !list.querySelector(".seerr-request-checkbox:checked");
    });

    removeButton.addEventListener("click", async () => {
      const selected = [
        ...list.querySelectorAll(".seerr-request-checkbox:checked")
      ];

      if (!selected.length) return;
      if (!window.confirm(`Remove ${selected.length} selected request(s) from Seerr?`)) {
        return;
      }

      removeButton.disabled = true;
      status.textContent = "Removing selected requests…";

      try {
        for (const checkbox of selected) {
          const deleteResponse = await fetch(
            `/seerr-requests/${encodeURIComponent(checkbox.value)}`,
            { method: "DELETE" }
          );

          if (!deleteResponse.ok) {
            throw new Error(await deleteResponse.text() || "A request could not be removed.");
          }
        }

        await loadSeerrRequests();
      } catch (error) {
        status.textContent = error.message || "Could not remove the selected requests.";
        removeButton.disabled = false;
      }
    });

    requestButtons.append(list, removeButton);
  } catch (error) {
    requestButtons.replaceChildren();
    status.textContent = error.message || "Could not load requests.";
    requestButtons.appendChild(status);
  }
}

document
  .getElementById("refresh-requests")
  .addEventListener("click", loadSeerrRequests);

refreshOtherSourcesButton.addEventListener("click", loadOtherSourcesPage);

loadSeerrRequests();
renderQueryButtons(searchButtons, []);
updateShowToggleFromQuery();
loadOtherSourcesPage();

form.addEventListener("submit", async (event) => {
  event.preventDefault();

  updateShowToggleFromQuery();

  status.textContent = "Running query…";
  result.textContent = "";
  result.hidden = true;
  options.replaceChildren();
  submitButton.disabled = true;

  try {
    const response = await fetch("/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        queryId: (() => {
          const query = queryIdInput.value.trim();

          if (hasExplicitMediaPrefix(query)) {
            currentQueryId = query;
          } else if (/^\d+$/.test(query)) {
            currentQueryId = `${showToggle.checked ? "2" : "1"}.${query}`;
          } else {
            currentQueryId = query;
          }

          return currentQueryId;
        })()
      })
    });

    const responseText = await response.text();

    if (!response.ok) {
      throw new Error(
        responseText.trim() ||
        `The query request failed (HTTP ${response.status}, ${responseText.length} byte(s) of output)`
      );
    }

    let data;
    try {
      data = JSON.parse(responseText);
    } catch {
      throw new Error(
        `The query returned an unparseable response (HTTP ${response.status}); first 300 characters: ${responseText.slice(0, 300)}`
      );
    }

    showToggle.disabled = true;

    if (data.mode === "text") {
      result.textContent = data.text || "";
      result.hidden = false;

      const candidates = [
        queryIdInput.value,
        data.downloadUrl,
        data.torrentId,
        data.id
      ].filter(value => value != null).map(String);

      let torrentId = null;

      for (const value of candidates) {
        const match = value.match(/(?:\/torrents\/|\/download\/|\/torrent-file\/)(\d+)/i);
        if (match) {
          torrentId = match[1];
          break;
        }
      }

      if (torrentId) {
        const params = new URLSearchParams();
        const title = data.name || data.title || "";
        const season = data.season;

        if (title) params.set("name", title);
        if (season != null && season !== "") {
          params.set("season", String(season));
        }

        const link = document.createElement("a");
        link.textContent = "Get torrent";
        link.className = "download-button";
        link.href = `/torrent-file/${torrentId}${params.size ? `?${params}` : ""}`;
        options.appendChild(link);
      } else {
        console.error("Could not find torrent ID for Get torrent button:", data);
      }

      status.textContent = "Query complete.";
      return;
    }

    if (data.mode !== "listing" || !Array.isArray(data.categories)) {
      throw new Error("The server response did not contain torrent options.");
    }

    renderListing(data);
    // The queried item is excluded from the other-sources block, so that block
    // repages itself for the new item on the page and page length kept.
    loadOtherSourcesPage();
    status.textContent = "Choose a category.";
  } catch (error) {
    status.textContent = error.message || "The request failed.";
  } finally {
    submitButton.disabled = false;
  }
});

function categoryHasTorrentInQbit(category) {
  const torrents = [
    ...(category.torrents || []),
    ...(category.subcategories || []).flatMap(
      (subcategory) => subcategory.torrents || []
    )
  ];

  return torrents.some((torrent) => torrent.inQbittorrent === true);
}

function grayOutCategoryButton(button, isLocked) {
  if (isLocked) {
    button.style.backgroundColor = "#3a3a3a";
    button.style.color = "#a0a0a0";
    button.style.borderColor = "#555";
    button.title = "Already in qBittorrent";
  } else {
    button.style.backgroundColor = "";
    button.style.color = "";
    button.style.borderColor = "";
    button.title = "";
  }
}

function categoryIsFullyLocked(category) {
  const subcategories = category.subcategories || [];

  if (subcategories.length === 0) {
    return categoryHasTorrentInQbit(category);
  }

  if ((category.name || "").trim().toLowerCase() === "specials") {
    const regularSpecials = subcategories.filter(
      (subcategory) =>
        !(subcategory.name || "").toLowerCase().includes("combinations")
    );

    // A Specials category containing only Combinations is always grayed out.
    if (regularSpecials.length === 0) {
      return true;
    }

    // Otherwise, determine the parent state from the regular Specials only.
    return regularSpecials.every(categoryHasTorrentInQbit);
  }

  return subcategories.every(categoryHasTorrentInQbit);
}

function renderListing(data) {
  options.replaceChildren();

  const heading = document.createElement("h2");
  heading.textContent = data.name || "Results";
  options.appendChild(heading);

  const showMatch = queryIdInput.value.trim().match(/^2\.(\d+)$/);
  if (showMatch) {
    const tmdbId = showMatch[1];
    const addToSeerrButton = document.createElement("button");
    addToSeerrButton.type = "button";
    addToSeerrButton.className = "download-button";
    addToSeerrButton.dataset.seerrTmdbId = tmdbId;

    addToSeerrButton.addEventListener("click", async () => {
      addToSeerrButton.disabled = true;
      status.textContent = "Adding show to Seerr…";

      try {
        const response = await fetch("/seerr-request", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            mediaType,
            tmdbId
          })
        });

        const message = await response.text();
        if (!response.ok) {
          throw new Error(message || "Could not add the show to Seerr.");
        }

        seerrRequestedTvIds.add(tmdbId);
        refreshSeerrRequestButtons();
        status.textContent = message || "Show added to Seerr.";

        // Refresh the side list without rerunning the torrent query.
        await loadSeerrRequests();
      } catch (error) {
        status.textContent = error.message || "Could not add the show to Seerr.";
        refreshSeerrRequestButtons();
      }
    });

    options.appendChild(addToSeerrButton);
    refreshSeerrRequestButtons();
  }

  const summary = document.createElement("p");
  summary.textContent =
    `${data.type || "Item"} · ${data.totalTorrents ?? 0} torrents`;
  options.appendChild(summary);

  const pinnedSection = document.createElement("section");
  pinnedSection.className = "pinned-section";
  options.appendChild(pinnedSection);

  const allTorrents = (data.categories || []).flatMap((category) => [
    ...(category.torrents || []),
    ...(category.subcategories || []).flatMap(
      (subcategory) => subcategory.torrents || []
    )
  ]);

  animeToggle.checked = allTorrents.some((torrent) =>
    /Anime \(Japanese-audio heuristic\): Yes/i.test(torrent.info || "")
  );

  const categoryButtons = document.createElement("div");
  categoryButtons.className = "category-buttons";

  const subcategoryDivider = document.createElement("div");
  subcategoryDivider.className = "subcategory-divider";
  subcategoryDivider.hidden = true;

  const subcategoryButtons = document.createElement("div");
  subcategoryButtons.className = "category-buttons";

  const torrentList = document.createElement("div");
  torrentList.id = "torrent-list";

  function selectParent(category, button) {
    for (const other of categoryButtons.querySelectorAll("button")) {
      other.setAttribute("aria-pressed", "false");
    }

    button.setAttribute("aria-pressed", "true");
    const parentLocked = categoryHasTorrentInQbit(category);
    subcategoryButtons.replaceChildren();

    const hasSubcategories =
      Array.isArray(category.subcategories) &&
      category.subcategories.length > 0;

    subcategoryDivider.hidden = !hasSubcategories;
    subcategoryDivider.textContent = hasSubcategories
      ? `Subcategories · ${category.name}`
      : "";

    if (Array.isArray(category.subcategories)) {
      for (const subcategory of category.subcategories) {
        const subButton = document.createElement("button");
        subButton.type = "button";
        subButton.className = "category-button";
        subButton.textContent =
          `${subcategory.name} (${(subcategory.torrents || []).length})`;

        const subcategoryLocked = categoryHasTorrentInQbit(subcategory);

        grayOutCategoryButton(subButton, subcategoryLocked);

        subButton.addEventListener("click", () => {
          for (const other of subcategoryButtons.querySelectorAll("button")) {
            other.setAttribute("aria-pressed", "false");
          }

          subButton.setAttribute("aria-pressed", "true");
          renderTorrents(
            subcategory,
            category.name,
            torrentList,
            data,
            animeToggle,
            subcategoryLocked
          );
        });

        subcategoryButtons.appendChild(subButton);
      }

      torrentList.replaceChildren();

      if (category.subcategories.length > 0) {
        subcategoryButtons.querySelector("button").click();
      } else {
        torrentList.textContent = "No subcategories were found.";
      }

      return;
    }

    renderTorrents(
      category,
      category.name,
      torrentList,
      data,
      animeToggle,
      parentLocked
    );
  }

  for (const category of data.categories || []) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "category-button";

    const count = Array.isArray(category.subcategories)
      ? category.subcategories.reduce(
          (total, subcategory) =>
            total + (subcategory.torrents || []).length,
          0
        )
      : (category.torrents || []).length;

    button.textContent = `${category.name} (${count})`;
    grayOutCategoryButton(button, categoryIsFullyLocked(category));

    button.addEventListener("click", () => selectParent(category, button));
    categoryButtons.appendChild(button);
  }

  options.appendChild(categoryButtons);
  options.appendChild(subcategoryDivider);
  options.appendChild(subcategoryButtons);
  options.appendChild(torrentList);

  renderPinnedSection(pinnedSection, data);

  if (data.categories?.length) {
    categoryButtons.querySelector("button").click();
  } else {
    torrentList.textContent = "No categories were found.";
  }
}

function downloadUnit(parentName, category) {
  const subcategoryName = category && category.name ? category.name : "";

  if (parentName === "Movie") {
    return "movie-0-0";
  }

  const seasonMatch = parentName.match(/^Season (\d+)$/);
  if (seasonMatch) {
    const season = Number(seasonMatch[1]);
    const episodeMatch = subcategoryName.match(/^Episode (\d+)$/);

    if (episodeMatch) {
      return `episode-${season}-${Number(episodeMatch[1])}`;
    }
    return `season-${season}-0`;
  }

  if (parentName === "Specials") {
    const specialMatch = subcategoryName.match(/^Special (\d+)$/);
    if (specialMatch) {
      return `special-0-${Number(specialMatch[1])}`;
    }
    return "special-0-0";
  }

  return "";
}

function makeStateBadge(state) {
  const badge = document.createElement("span");
  badge.className = "state-badge";
  badge.dataset.state = state === "external" ? "external" : "deprecated";
  badge.textContent =
    state === "external"
      ? "Already in the library from another source"
      : "Deprecated torrent";
  return badge;
}

function makeQbitBadge() {
  const badge = document.createElement("span");
  badge.textContent = "Already in qBittorrent";
  badge.setAttribute("role", "status");
  badge.style.cssText =
    "display:inline-block;margin-left:.5rem;padding:.25rem .5rem;" +
    "border:1px solid #3a7d55;border-radius:6px;background:#203b2b;" +
    "color:#c7f0d2;font-size:.85rem;";
  return badge;
}

function makeRemoveButton(row, applyRowChange) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "download-button remove-button";
  button.textContent = "Remove from qBittorrent";
  button.title =
    "Deletes the torrent and its downloaded files in qBittorrent. Files already in the media library are not touched.";

  button.addEventListener("click", async () => {
    if (!window.confirm(
      "Remove this torrent from qBittorrent and permanently delete its downloaded content files?"
    )) {
      return;
    }

    button.disabled = true;
    status.textContent = "Removing…";

    try {
      const response = await fetch(row.removeUrl, { method: "DELETE" });
      const message = await response.text();

      if (!response.ok) {
        throw new Error(
          message || `qBittorrent removal failed (HTTP ${response.status}).`
        );
      }

      applyRowChange(row, true);
      status.textContent = message;
    } catch (error) {
      status.textContent = `Could not remove it: ${error.message}`;
      button.disabled = false;
    }
  });

  return button;
}

function makeRecheckButton(row, applyRowChange) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "download-button recheck-button";
  button.textContent = "Recheck stored record";
  button.title =
    "Asks the media library and qBittorrent again. The record clears only once the content is gone from the media library.";

  button.addEventListener("click", async () => {
    if (!row.checkUrl) {
      status.textContent =
        "This entry has no library record to recheck; run the query again to refresh it.";
      return;
    }

    button.disabled = true;
    status.textContent = "Rechecking…";

    try {
      const response = await fetch(row.checkUrl);
      const text = await response.text();

      let result;
      try {
        result = JSON.parse(text);
      } catch {
        throw new Error(
          `The check returned an unreadable response (HTTP ${response.status}): ${text.slice(0, 200)}`
        );
      }

      if (!response.ok) {
        throw new Error(
          result.message || `The check failed (HTTP ${response.status}).`
        );
      }

      if (result.cleared) {
        applyRowChange(row, true);
      } else {
        row.inQbittorrent = result.inQbittorrent === true;
        applyRowChange(row, false);
      }

      status.textContent = result.message;
    } catch (error) {
      status.textContent = `Recheck failed: ${error.message}`;
      button.disabled = false;
    }
  });

  return button;
}

function makeEntryRow(row, applyRowChange) {
  const rowElement = document.createElement("div");

  const name = document.createElement("h4");
  const fallbackName = row.id != null ? `Torrent ${row.id}` : "Library content";
  name.textContent = row.name || fallbackName;
  rowElement.appendChild(name);

  if (row.label) {
    const unit = document.createElement("span");
    unit.className = "unit-label";
    unit.textContent = row.label;
    rowElement.appendChild(unit);
  }

  rowElement.appendChild(makeStateBadge(row.state));

  if (row.inQbittorrent === true) {
    rowElement.appendChild(makeQbitBadge());
  }

  if (row.grade != null && row.grade !== "") {
    const grade = Math.max(0, Math.min(100, Number(row.grade) || 0));
    const score = document.createElement("span");
    score.className = "score-badge";
    score.textContent = `${grade.toFixed(1)}/100`;
    score.style.backgroundColor = scoreColor(grade);
    score.style.color = grade >= 50 && grade < 72 ? "#1f2937" : "#fff";
    rowElement.appendChild(score);
  }

  if (row.info) {
    const details = document.createElement("pre");
    details.textContent = row.info;
    rowElement.appendChild(details);
  }

  if (row.state === "deprecated" && row.inQbittorrent === true && row.removeUrl) {
    rowElement.appendChild(makeRemoveButton(row, applyRowChange));
  } else if (row.checkUrl) {
    rowElement.appendChild(makeRecheckButton(row, applyRowChange));
  }

  return rowElement;
}

function renderPinnedSection(section, listing) {
  section.replaceChildren();

  const pinned = listing.pinned || [];
  if (!pinned.length) {
    section.hidden = true;
    return;
  }

  const applyRowChange = (row, cleared) => {
    if (cleared) {
      listing.pinned = (listing.pinned || []).filter(
        (entry) => entry.unitKey !== row.unitKey
      );
    }
    renderListing(listing);
  };

  const heading = document.createElement("h3");
  heading.textContent = "Content you already have for this item";
  section.appendChild(heading);

  const note = document.createElement("p");
  note.textContent =
    "Nothing here deletes files from the server. Only a torrent still sitting in qBittorrent " +
    "can be removed, and content this site never downloaded must be deleted by hand. A " +
    "record clears itself once the content is gone from the media library, so recheck it " +
    "after you delete files yourself.";
  section.appendChild(note);

  appendPinnedGroup(
    section,
    "Delisted from this tracker or replaced by a season pack",
    pinned.filter((entry) => entry.state !== "external"),
    applyRowChange
  );

  appendPinnedGroup(
    section,
    "Already in the media library from another source",
    pinned.filter((entry) => entry.state === "external"),
    applyRowChange
  );
}

function appendPinnedGroup(section, title, rows, applyRowChange) {
  if (!rows.length) return;

  const groupHeading = document.createElement("h4");
  groupHeading.className = "pinned-group-heading";
  groupHeading.textContent = title;
  section.appendChild(groupHeading);

  for (const entry of rows) {
    const entryRow = makeEntryRow(entry, applyRowChange);
    entryRow.className = "pinned-row";
    section.appendChild(entryRow);
  }
}

function otherSourcesPageLabel() {
  return otherSourcesPageLength === "all"
    ? "all"
    : String(otherSourcesPageLength);
}

function otherSourcesPage() {
  return otherSourcesPageLength === "all"
    ? 1
    : Math.floor(otherSourcesFirstRow / otherSourcesPageLength) + 1;
}

function otherSourcesPageCount() {
  if (otherSourcesPageLength === "all") return 1;
  return Math.max(1, Math.ceil(otherSourcesTotal / otherSourcesPageLength));
}

function applyOtherSourcesRowChange(row, cleared) {
  if (cleared) {
    otherSourcesRows = otherSourcesRows.filter(
      (entry) => entry.unitKey !== row.unitKey
    );
    otherSourcesTotal = Math.max(0, otherSourcesTotal - 1);
  }

  renderOtherSourcesBlock();
}

function markOtherSourcesTorrentState(torrentId, inQbittorrent) {
  let touched = false;

  for (const row of otherSourcesRows) {
    if (row.id != null && String(row.id) === String(torrentId)) {
      row.inQbittorrent = inQbittorrent;
      touched = true;
    }
  }

  if (touched) renderOtherSourcesBlock();
}

function renderOtherSourcesBlock() {
  otherSourcesContent.replaceChildren();

  if (!otherSourcesTotal) {
    const empty = document.createElement("p");
    empty.className = "source-note";
    empty.textContent =
      "The library map holds nothing from another source, no episode a season pack replaced, and no delisted torrent.";
    otherSourcesContent.appendChild(empty);
    renderOtherSourcesPagers();
    return;
  }

  if (!otherSourcesRows.length) {
    const empty = document.createElement("p");
    empty.className = "source-note";
    empty.textContent =
      "This page has no rows. Choose another page length or go to a previous page.";
    otherSourcesContent.appendChild(empty);
    renderOtherSourcesPagers();
    return;
  }

  let group = null;
  let groupKey = null;

  for (const row of otherSourcesRows) {
    if (groupKey !== String(row.tmdbId)) {
      groupKey = String(row.tmdbId);

      group = document.createElement("div");
      group.className = "source-group";

      const name = document.createElement("h4");
      name.textContent = row.itemName || `TMDB ${row.tmdbId}`;
      group.appendChild(name);

      otherSourcesContent.appendChild(group);
    }

    const entryRow = makeEntryRow(row, applyOtherSourcesRowChange);
    entryRow.className = "source-row";
    group.appendChild(entryRow);
  }

  renderOtherSourcesPagers();
}

function renderOtherSourcesPagers() {
  const lengthIsNumber = otherSourcesPageLength !== "all";

  for (const [index, pager] of otherSourcesPagers.entries()) {
    pager.replaceChildren();

    if (index === 0) {
      const note = document.createElement("p");
      note.className = "pager-note";
      note.textContent =
        `Page ${otherSourcesPage()} of ${otherSourcesPageCount()} · ` +
        `${otherSourcesPageLabel()} rows per page · ` +
        `${otherSourcesTotal} row(s) in all`;
      pager.appendChild(note);
    }

    const previousButton = document.createElement("button");
    previousButton.type = "button";
    previousButton.textContent = "Previous page";
    previousButton.title = "Go to the previous page of this block";
    previousButton.disabled = !lengthIsNumber || otherSourcesFirstRow === 0;
    previousButton.addEventListener("click", () => {
      if (otherSourcesPageLength === "all") return;
      otherSourcesFirstRow = Math.max(
        0,
        otherSourcesFirstRow - otherSourcesPageLength
      );
      loadOtherSourcesPage();
    });
    pager.appendChild(previousButton);

    const nextButton = document.createElement("button");
    nextButton.type = "button";
    nextButton.textContent = "Next page";
    nextButton.title = "Go to the next page of this block";
    nextButton.disabled =
      !lengthIsNumber ||
      otherSourcesFirstRow + otherSourcesPageLength >= otherSourcesTotal;
    nextButton.addEventListener("click", () => {
      if (otherSourcesPageLength === "all") return;

      const nextStart = otherSourcesFirstRow + otherSourcesPageLength;
      if (nextStart >= otherSourcesTotal) return;

      otherSourcesFirstRow = nextStart;
      loadOtherSourcesPage();
    });
    pager.appendChild(nextButton);

    for (const option of PAGE_LENGTHS) {
      const sizeButton = document.createElement("button");
      sizeButton.type = "button";
      sizeButton.textContent = option.label;
      sizeButton.title = `Show ${option.label} rows per page in this block`;
      sizeButton.setAttribute(
        "aria-pressed",
        option.value === otherSourcesPageLength ? "true" : "false"
      );
      sizeButton.addEventListener("click", () => {
        setOtherSourcesPageLength(option.value);
      });
      pager.appendChild(sizeButton);
    }
  }
}

function setOtherSourcesPageLength(value) {
  if (value === otherSourcesPageLength) return;

  const firstRow = otherSourcesPageLength === "all" ? 0 : otherSourcesFirstRow;
  otherSourcesPageLength = value;

  // Keeping the first visible row means a page-length change does not jump the
  // reader away from the entry they were looking at.
  otherSourcesFirstRow =
    value === "all" ? 0 : Math.floor(firstRow / value) * value;

  loadOtherSourcesPage();
}

async function loadOtherSourcesPage() {
  const requestId = ++otherSourcesRequest;
  const size =
    otherSourcesPageLength === "all"
      ? "all"
      : String(otherSourcesPageLength);
  const offset =
    otherSourcesPageLength === "all" ? 0 : otherSourcesFirstRow;

  otherSourcesContent.replaceChildren();

  const pending = document.createElement("p");
  pending.className = "source-note";
  pending.textContent = "Loading this page…";
  otherSourcesContent.appendChild(pending);

  try {
    const response = await fetch(
      `/library-leftovers?tmdbId=${otherSourcesTmdbId()}` +
      `&offset=${offset}&size=${size}`
    );
    const text = await response.text();

    let data;
    try {
      data = JSON.parse(text);
    } catch {
      // The server's own message is plain text, so show it instead of a parse error.
      throw new Error(
        text.trim() ||
        `This page returned an unreadable response (HTTP ${response.status}).`
      );
    }

    if (!response.ok) {
      throw new Error(
        data.error ||
        text.trim() ||
        `This page request failed (HTTP ${response.status}).`
      );
    }

    // A newer page request won while this one was in flight.
    if (requestId !== otherSourcesRequest) return;

    otherSourcesRows = data.rows || [];
    otherSourcesTotal = data.total ?? 0;

    if (otherSourcesPageLength !== "all") {
      const lastStart =
        (otherSourcesPageCount() - 1) * otherSourcesPageLength;
      if (otherSourcesFirstRow > lastStart) {
        otherSourcesFirstRow = lastStart;
      }
    }

    renderOtherSourcesBlock();
  } catch (error) {
    if (requestId !== otherSourcesRequest) return;

    otherSourcesContent.replaceChildren();

    const message = document.createElement("p");
    message.className = "source-note";
    message.textContent = error.message || "Could not load this page.";
    otherSourcesContent.appendChild(message);

    renderOtherSourcesPagers();
  }
}

function scoreColor(score) {
  const stops = [
    { score: 0, color: [80, 0, 0] },       // dark red
    { score: 25, color: [220, 38, 38] },   // red
    { score: 45, color: [249, 115, 22] },  // orange
    { score: 60, color: [234, 179, 8] },   // yellow
    { score: 70, color: [132, 204, 22] },  // semi-green
    { score: 100, color: [21, 128, 61] }   // green
  ];

  const value = Math.max(0, Math.min(100, score));
  let index = 0;

  while (index < stops.length - 1 && value > stops[index + 1].score) {
    index++;
  }

  const start = stops[index];
  const end = stops[Math.min(index + 1, stops.length - 1)];
  const fraction = (value - start.score) / (end.score - start.score);

  const rgb = start.color.map((channel, i) =>
    Math.round(channel + (end.color[i] - channel) * fraction)
  );

  return `rgb(${rgb.join(", ")})`;
}

function renderTorrents(category, parentName, container, listing, animeCheckbox, downloadsLocked = false) {
  container.replaceChildren();

  const heading = document.createElement("h3");
  heading.textContent =
    `${parentName} — ${category.name} — torrents ranked by grade`;
  container.appendChild(heading);

  if (!Array.isArray(category.torrents) || category.torrents.length === 0) {
    const emptyMessage = document.createElement("p");
    emptyMessage.textContent = "No torrents in this category could be graded.";
    container.appendChild(emptyMessage);
    return;
  }

  const list = document.createElement("ol");

  for (const torrent of category.torrents) {
    const item = document.createElement("li");

    const torrentName = document.createElement("h4");
    torrentName.textContent = torrent.name || `Torrent ${torrent.id}`;
    item.appendChild(torrentName);

    const link = document.createElement("a");
    link.textContent = torrent.url;
    link.href = torrent.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    item.appendChild(link);

    const grade = Math.max(0, Math.min(100, Number(torrent.grade) || 0));
    const score = document.createElement("span");
    score.className = "score-badge";
    score.textContent = `${grade.toFixed(1)}/100`;
    score.style.backgroundColor = scoreColor(grade);
    score.style.color = grade >= 50 && grade < 72 ? "#1f2937" : "#fff";
    score.setAttribute("aria-label", `Grade: ${grade.toFixed(1)} out of 100`);
    item.appendChild(score);

    if (torrent.inQbittorrent === true) {
      const qbitNotice = document.createElement("span");
      qbitNotice.textContent = "Already in qBittorrent";
      qbitNotice.setAttribute("role", "status");
      qbitNotice.style.cssText =
        "display:inline-block;margin-left:.5rem;padding:.25rem .5rem;" +
        "border:1px solid #3a7d55;border-radius:6px;background:#203b2b;" +
        "color:#c7f0d2;font-size:.85rem;";
      item.appendChild(qbitNotice);
    }

    const downloadButton = document.createElement("button");
    downloadButton.type = "button";
    downloadButton.textContent = "Send to qBittorrent";
    downloadButton.className = "download-button";

    const fileParams = new URLSearchParams({
      name: listing.name || ""
    });

    if (parentName !== "Movie") {
      const seasonMatch = parentName.match(/^Season (\d+)$/);

      if (seasonMatch) {
        fileParams.set("season", seasonMatch[1]);
      } else if (parentName === "Specials") {
        fileParams.set("season", "special");
      }
    }

    const getTorrentLink = document.createElement("a");
    getTorrentLink.textContent = "Get torrent";
    getTorrentLink.className = "download-button";
    getTorrentLink.href =
      `/torrent-file/${encodeURIComponent(torrent.id)}?${fileParams}`;

    if (downloadsLocked) {
      downloadButton.disabled = true;
      downloadButton.textContent = "Already in qBittorrent";
      downloadButton.title =
        "Downloads are disabled because this category contains a torrent already in qBittorrent";
    }

    if (torrent.inQbittorrent === true) {
      const removeButton = document.createElement("button");
      removeButton.type = "button";
      removeButton.textContent = "Remove from qBittorrent";
      removeButton.className = "download-button remove-button";

      removeButton.addEventListener("click", async () => {
        if (!window.confirm(
          "Remove this torrent from qBittorrent and permanently delete its content files?"
        )) return;

        removeButton.disabled = true;
        status.textContent = "Removing torrent and content files…";

        try {
          const response = await fetch(
            `/qbit-torrents/${encodeURIComponent(torrent.id)}`,
            { method: "DELETE" }
          );
          const message = await response.text();

          if (!response.ok) {
            throw new Error(message || "Could not remove the torrent.");
          }

          // Update every occurrence in this listing, then redraw its category locks.
          for (const category of listing.categories || []) {
            for (const item of category.torrents || []) {
              if (String(item.id) === String(torrent.id)) {
                item.inQbittorrent = false;
              }
            }
            for (const subcategory of category.subcategories || []) {
              for (const item of subcategory.torrents || []) {
                if (String(item.id) === String(torrent.id)) {
                  item.inQbittorrent = false;
                }
              }
            }
          }

          markOtherSourcesTorrentState(torrent.id, false);
          renderListing(listing);
          status.textContent = message || "Removed; category locks updated.";
        } catch (error) {
          status.textContent = error.message || "Could not remove the torrent.";
          removeButton.disabled = false;
        }
      });

      item.append(" ", removeButton);
    }

    downloadButton.addEventListener("click", async () => {
      const isMovie = parentName === "Movie";
      const type = isMovie
        ? (animeCheckbox.checked ? "anime_movie" : "movie")
        : (animeCheckbox.checked ? "anime" : "show");

      const params = new URLSearchParams({ type });

      if (!isMovie) {
        const seasonMatch = parentName.match(/^Season (\d+)$/);
        const isSpecial = parentName === "Specials";

        if (seasonMatch) {
          params.set("season", seasonMatch[1]);
        } else if (isSpecial) {
          params.set("season", "special");
        } else {
          status.textContent = "Could not determine the show's season.";
          return;
        }

        params.set("name", listing.name || "");
      }

      const unit = downloadUnit(parentName, category);
      if (unit) {
        params.set("unit", unit);
      }

      if (/^[12]\.\d+$/.test(currentQueryId)) {
        params.set("item", currentQueryId);
      }

      if (torrent.name) {
        params.set("title", torrent.name);
      }

      downloadButton.disabled = true;
      status.textContent = "Sending torrent to qBittorrent…";

      try {
        const response = await fetch(
          `${torrent.downloadUrl}?${params.toString()}`
        );
        const message = await response.text();

        if (!response.ok) {
          throw new Error(message || `Request failed (${response.status})`);
        }

        // Reflect the successful add in this listing so the notice and locks update.
        for (const category of listing.categories || []) {
          for (const item of category.torrents || []) {
            if (String(item.id) === String(torrent.id)) {
              item.inQbittorrent = true;
            }
          }

          for (const subcategory of category.subcategories || []) {
            for (const item of subcategory.torrents || []) {
              if (String(item.id) === String(torrent.id)) {
                item.inQbittorrent = true;
              }
            }
          }
        }

        markOtherSourcesTorrentState(torrent.id, true);
        renderListing(listing);
        status.textContent = message || "Torrent sent to qBittorrent.";
      } catch (error) {
        status.textContent = error.message || "Could not send the torrent.";
      } finally {
        downloadButton.disabled = false;
      }
    });

    item.append(" ", downloadButton, " ", getTorrentLink);

    const details = document.createElement("pre");
    details.textContent = torrent.info || "(No torrent details returned)";
    item.appendChild(details);

    list.appendChild(item);
  }

  container.appendChild(list);
}
