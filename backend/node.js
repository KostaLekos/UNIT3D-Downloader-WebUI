"use strict";

const http = require("http");
const { spawn } = require("child_process");

const HOST = "0.0.0.0";
const PORT = 30402;
const fs = require("fs");
const path = require("path");
const https = require("https");

const BACKEND_DIR = __dirname;
const PYTHON_SCRIPT = path.join(BACKEND_DIR, "torrent_picker.py");
const TORRENT_DOWNLOADER_SCRIPT = path.join(BACKEND_DIR, "torrent_downloader.py");
const TORRENT_REMOVER_SCRIPT = path.join(BACKEND_DIR, "torrent_remover.py");
const LIBRARY_CHECK_SCRIPT = path.join(BACKEND_DIR, "jellyfin_check.py");
const LIBRARY_SCAN_SCRIPT = path.join(BACKEND_DIR, "jellyfin_scan.py");
const LIBRARY_LEFTOVERS_SCRIPT = path.join(BACKEND_DIR, "library_leftovers.py");
const SEERR_SCRIPT = path.join(BACKEND_DIR, "seerr_requests.py");
const TMDB_SEARCH_SCRIPT = path.join(BACKEND_DIR, "tmdb_search.py");

const MAX_BODY_BYTES = 16 * 1024;
const TIMEOUT_MS = 605_000;
const TORRENT_CACHE_DIR = path.join(__dirname, ".torrent_cache");
const MAX_TORRENT_BYTES = 50 * 1024 * 1024;

const SECRETS_FILE = path.join(__dirname, "secrets.json");

let pickerQueue = Promise.resolve();

async function acquirePickerLock() {
  const previous = pickerQueue;
  let unlock;

  pickerQueue = new Promise((resolve) => {
    unlock = resolve;
  });

  await previous;
  return unlock;
}

let secrets;

function normalizeTrackerURL(value) {
  return value.trim()
    .replace(/^https?:\/\//i, "")
    .replace(/\/+$/, "");
}

function normalizeServiceURL(value) {
  const trimmed = value.trim();

  if (!trimmed) return "";

  const withScheme = /^https?:\/\//i.test(trimmed)
    ? trimmed
    : `https://${trimmed}`;

  return withScheme.replace(/\/+$/, "");
}

try {
  secrets = JSON.parse(fs.readFileSync(SECRETS_FILE, "utf8"));

  secrets.trackerURL = normalizeTrackerURL(secrets.trackerURL ?? "");
  secrets.seerrURL = normalizeServiceURL(secrets.seerrURL ?? "");
  secrets.qbitURL = normalizeServiceURL(secrets.qbitURL ?? "");
  secrets.jellyfinURL = normalizeServiceURL(secrets.jellyfinURL ?? "");

  if (!secrets.trackerURL?.trim()) {
    throw new Error("The Tracker URL is missing or empty");
  }

  if (!secrets.trackerApiKey?.trim()) {
    throw new Error("The Tracker API key is missing or empty");
  }

  if (!secrets.tmdbReadAccessToken?.trim()) {
    throw new Error("The TMDB token is missing or empty");
  }

  if (!secrets.qbitURL?.trim()) {
    throw new Error("The Qbit URL is missing or empty");
  }

  if (!secrets.qbitUsername?.trim()) {
    throw new Error("The Qbit username is missing or empty");
  }

  if (!secrets.qbitPassword?.trim()) {
    throw new Error("The Qbit password key is missing or empty");
  }

  if (!secrets.jellyfinURL?.trim()) {
    throw new Error("The Jellyfin URL is missing or empty");
  }

  if (!secrets.jellyfinApiKey?.trim()) {
    throw new Error("The Jellyfin API key is missing or empty");
  }
} catch (error) {
  console.error(`Could not load ${SECRETS_FILE}:`, error.message);
  process.exit(1);
}

const TRACKER_URL = secrets.trackerURL;
const TRACKER_API_KEY = secrets.trackerApiKey.trim();
const TMDB_READ_ACCESS_TOKEN = secrets.tmdbReadAccessToken.trim();
const SEERR_URL = secrets.seerrURL;
const SEERR_API_KEY = secrets.seerrApiKey.trim();
const QBIT_URL = secrets.qbitURL;
const QBIT_USER = secrets.qbitUsername.trim();
const QBIT_PASS = secrets.qbitPassword.trim();
const JELLYFIN_URL = secrets.jellyfinURL;
const JELLYFIN_API_KEY = secrets.jellyfinApiKey.trim();

function fetchTmdbTitle(mediaType, tmdbId) {
  return new Promise((resolve) => {
    const kind = mediaType === "tv" ? "tv" : "movie";
    const url = new URL(
      `https://api.themoviedb.org/3/${kind}/${encodeURIComponent(tmdbId)}`
    );

    const request = https.get(
      url,
      {
        headers: {
          Authorization: `Bearer ${TMDB_READ_ACCESS_TOKEN}`,
          Accept: "application/json"
        }
      },
      (response) => {
        let body = "";

        response.setEncoding("utf8");
        response.on("data", (chunk) => { body += chunk; });
        response.on("end", () => {
          if (response.statusCode !== 200) return resolve(null);

          try {
            const data = JSON.parse(body);
            resolve(data.title || data.name || null);
          } catch {
            resolve(null);
          }
        });
      }
    );

    request.on("error", () => resolve(null));
  });
}

function fetchTorrentFile(url, destination) {
  return new Promise((resolve, reject) => {
    const parsed = new URL(url);

    // Only allow downloads from the tracker host; don't turn this into
    // a general-purpose URL fetcher.
    if (parsed.protocol !== "https:" || parsed.hostname !== TRACKER_URL) {
      return reject(new Error("Invalid tracker download URL"));
    }

    const request = https.get(parsed, (response) => {
      if (
        response.statusCode >= 300 &&
        response.statusCode < 400 &&
        response.headers.location
      ) {
        response.resume();
        return reject(new Error("Tracker returned a redirect"));
      }

      if (response.statusCode !== 200) {
        response.resume();
        return reject(new Error(`Tracker download failed (${response.statusCode})`));
      }

      const chunks = [];
      let totalBytes = 0;

      response.on("data", (chunk) => {
        totalBytes += chunk.length;
        if (totalBytes > MAX_TORRENT_BYTES) {
          request.destroy(new Error("Torrent file exceeds size limit"));
          return;
        }
        chunks.push(chunk);
      });

      response.on("end", () => {
        if (totalBytes === 0) {
          return reject(new Error("Tracker returned an empty file"));
        }

        const tempPath = `${destination}.tmp`;
        fs.writeFile(tempPath, Buffer.concat(chunks), (error) => {
          if (error) return reject(error);
          fs.rename(tempPath, destination, (renameError) => {
            if (renameError) return reject(renameError);
            resolve();
          });
        });
      });

      response.on("error", reject);
    });

    request.setTimeout(30_000, () => {
      request.destroy(new Error("Tracker download timed out"));
    });
    request.on("error", reject);
  });
}


const server = http.createServer((req, res) => {
  function reply(status, message) {
    if (res.headersSent || res.destroyed) return;
    res.writeHead(status, { "Content-Type": "text/plain; charset=utf-8" });
    res.end(message);
  }

  if (req.method === "POST" && req.url === "/seerr-request") {
    let body = "";
    let bodyBytes = 0;

    req.on("data", (chunk) => {
      bodyBytes += chunk.length;

      if (bodyBytes > MAX_BODY_BYTES) {
        reply(413, "Request body too large.");
        req.destroy();
        return;
      }

      body += chunk.toString("utf8");
    });

    req.on("end", () => {
      if (res.destroyed || res.writableEnded) return;

      let input;
      try {
        input = JSON.parse(body);
      } catch {
        return reply(400, "Invalid JSON.");
      }

      const mediaType = input.mediaType;
      const tmdbId = String(input.tmdbId || "");

      if (!["tv", "movie"].includes(mediaType) || !/^\d+$/.test(tmdbId)) {
        return reply(400, "A valid TV or movie TMDB ID is required.");
      }

      const child = spawn(
        "python3",
        [SEERR_SCRIPT, "add", mediaType, tmdbId],
        {
          cwd: BACKEND_DIR,
          env: {
            ...process.env,
            SEERR_URL,
            SEERR_API_KEY
          },
          stdio: ["ignore", "pipe", "pipe"]
        }
      );

      let stdout = "";
      let stderr = "";

      child.stdout.setEncoding("utf8");
      child.stderr.setEncoding("utf8");
      child.stdout.on("data", chunk => { stdout += chunk; });
      child.stderr.on("data", chunk => { stderr += chunk; });

      child.on("error", error => {
        console.error("Could not start Seerr request:", error);
        reply(500, "Could not start the Seerr request.");
      });

      child.on("close", code => {
        if (res.writableEnded || res.destroyed) return;

        if (code !== 0) {
          console.error("Seerr request failed:", stderr);
          reply(502, stderr.trim() || "Seerr request failed.");
          return;
        }

        reply(200, stdout.trim() || "Show added to Seerr.");
      });
    });

    return;
  }

  const seerrMatch = req.url.match(/^\/seerr-requests(?:\/(\d+))?$/);

  if (seerrMatch && (req.method === "GET" || req.method === "DELETE")) {
    const requestId = seerrMatch[1];

    if (req.method === "DELETE" && !requestId) {
      return reply(400, "A request ID is required.");
    }

    const args = requestId
      ? [SEERR_SCRIPT, "delete", requestId]
      : [SEERR_SCRIPT];

    const child = spawn("python3", ["-u", ...args], {
      cwd: BACKEND_DIR,
      env: {
        ...process.env,
        SEERR_URL,
        SEERR_API_KEY
      },
      stdio: ["ignore", "pipe", "pipe"]
    });

    let stdout = "";
    let stderr = "";

    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stdout.on("data", chunk => { stdout += chunk; });
    child.stderr.on("data", chunk => { stderr += chunk; });

    child.on("error", error => {
      console.error("Could not start Seerr request operation:", error);
      reply(500, "Could not start the Seerr request operation.");
    });

    child.on("close", async (code) => {
      if (res.writableEnded || res.destroyed) return;

      if (code !== 0) {
        console.error("Seerr request operation failed:", stderr);
        reply(502, stderr.trim() || "Seerr request operation failed.");
        return;
      }

      res.writeHead(200, {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store"
      });
      try {
        const data = JSON.parse(stdout);

        await Promise.all((data.requests || []).map(async (request) => {
          const media = request.media || {};
          const tmdbId = media.tmdbId;
          const mediaType = media.mediaType || request.type;

          if (!tmdbId) return;

          const title = await fetchTmdbTitle(mediaType, tmdbId);
          if (title) media.title = title;
        }));

        res.end(JSON.stringify(data));
      } catch (error) {
        console.error("Could not add TMDB titles to Seerr requests:", error);
        reply(502, "Could not process Seerr requests.");
      }
    });

    return;
  }
  const searchUrl = new URL(req.url, `http://${req.headers.host || "localhost"}`);

  if (req.method === "GET" && searchUrl.pathname === "/tmdb-search") {
    const query = (searchUrl.searchParams.get("q") || "").trim();

    if (!query) {
      res.writeHead(400, { "Content-Type": "application/json; charset=utf-8" });
      return res.end(JSON.stringify({ error: "A search query is required." }));
    }

    if (query.length > 200) {
      res.writeHead(400, { "Content-Type": "application/json; charset=utf-8" });
      return res.end(JSON.stringify({ error: "Search query is too long." }));
    }

    const child = spawn(
      "python3",
      [TMDB_SEARCH_SCRIPT, query],
      {
        cwd: BACKEND_DIR,
        env: {
          ...process.env,
          TMDB_READ_ACCESS_TOKEN
        },
        stdio: ["ignore", "pipe", "pipe"]
      }
    );

    let stdout = "";
    let stderr = "";

    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stdout.on("data", chunk => { stdout += chunk; });
    child.stderr.on("data", chunk => { stderr += chunk; });

    child.on("error", error => {
      console.error("Could not start TMDB search:", error);
      if (!res.headersSent) {
        res.writeHead(500, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ error: "Could not start TMDB search." }));
      }
    });

    child.on("close", code => {
      if (res.writableEnded || res.destroyed) return;

      if (code !== 0) {
        console.error("TMDB search failed:", stderr);
        res.writeHead(502, { "Content-Type": "application/json; charset=utf-8" });
        return res.end(JSON.stringify({ error: "TMDB search failed." }));
      }

      try {
        JSON.parse(stdout);
        res.writeHead(200, {
          "Content-Type": "application/json; charset=utf-8",
          "Cache-Control": "no-store"
        });
        res.end(stdout);
      } catch {
        res.writeHead(502, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ error: "TMDB returned an invalid response." }));
      }
    });

    return;
  }
  res.setHeader("X-Content-Type-Options", "nosniff");

const removeQbitMatch =
  req.method === "DELETE" &&
  req.url.match(/^\/qbit-torrents\/(\d+)$/);

if (removeQbitMatch) {
  const torrentId = removeQbitMatch[1];
  const child = spawn(
    "python3",
    ["-u", TORRENT_REMOVER_SCRIPT, torrentId],
    {
      cwd: BACKEND_DIR,
      env: {
        ...process.env,
        QBIT_URL,
        QBIT_USER,
        QBIT_PASS,
        TRACKER_URL,
        TMDB_READ_ACCESS_TOKEN

      },
      stdio: ["ignore", "pipe", "pipe"]
    }
  );

  let stdout = "";
  let stderr = "";

  child.stdout.setEncoding("utf8");
  child.stderr.setEncoding("utf8");
  child.stdout.on("data", chunk => { stdout += chunk; });
  child.stderr.on("data", chunk => { stderr += chunk; });

  child.on("error", error => {
    console.error("Could not start torrent remover:", error);
    reply(500, "Could not start the torrent remover.");
  });

  child.on("close", code => {
    if (res.writableEnded || res.destroyed) return;

    if (code !== 0) {
      console.error("Torrent removal failed:", stderr);
      reply(502, stderr.trim() || "Could not remove the torrent.");
      return;
    }

    reply(200, stdout.trim() || "Removed torrent and its content files.");
  });

  return;
}

const libraryItemMatch =
  req.method === "GET" && /^\/library-items(?:\?|$)/.test(req.url);

  if (libraryItemMatch) {
    const requestUrl = new URL(req.url, `http://${req.headers.host || "localhost"}`);
    const tmdbId = requestUrl.searchParams.get("tmdbId") || "";
    const kind = requestUrl.searchParams.get("kind") || "";
    const season = requestUrl.searchParams.get("season") || "";
    const episode = requestUrl.searchParams.get("episode") || "";

    if (
      !/^\d+$/.test(tmdbId) ||
      !["movie", "show"].includes(kind) ||
      !/^\d+$/.test(season) ||
      !/^\d+$/.test(episode)
    ) {
      return reply(400, "tmdbId, kind, season, and episode are required.");
    }

    const child = spawn(
      "python3",
      ["-u", LIBRARY_CHECK_SCRIPT, tmdbId, kind, season, episode],
      {
        cwd: BACKEND_DIR,
        env: {
          ...process.env,
          JELLYFIN_URL,
          JELLYFIN_API_KEY,
          QBIT_URL,
          QBIT_USER,
          QBIT_PASS
        },
        stdio: ["ignore", "pipe", "pipe"]
      }
    );

    let stdout = "";
    let stderr = "";

    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stdout.on("data", chunk => { stdout += chunk; });
    child.stderr.on("data", chunk => { stderr += chunk; });

    child.on("error", error => {
      console.error("Could not start the library record check:", error);
      reply(500, "Could not check the library record.");
    });

    child.on("close", code => {
      if (res.writableEnded || res.destroyed) return;

      if (code !== 0) {
        console.error("Library record check failed:", stderr);
        reply(502, stderr.trim() || "Could not check the library record.");
        return;
      }

      try {
        JSON.parse(stdout);
        res.writeHead(200, {
          "Content-Type": "application/json; charset=utf-8",
          "Cache-Control": "no-store"
        });
        res.end(stdout);
      } catch {
        console.error("Library record check returned invalid JSON:", stdout);
        reply(502, "The library record check returned an invalid response.");
      }
    });

    return;
  }

const otherSourcesMatch =
  req.method === "GET" && /^\/library-leftovers(?:\?|$)/.test(req.url);

  if (otherSourcesMatch) {
    const requestUrl = new URL(req.url, `http://${req.headers.host || "localhost"}`);
    const tmdbId = requestUrl.searchParams.get("tmdbId") || "0";
    const offset = requestUrl.searchParams.get("offset") || "0";
    const size = requestUrl.searchParams.get("size") || "10";

    if (
      !/^\d+$/.test(tmdbId) ||
      !/^\d+$/.test(offset) ||
      !/^(?:\d+|all)$/.test(size)
    ) {
      return reply(400, "tmdbId and offset must be numbers; size must be a number or \"all\".");
    }

    const child = spawn(
      "python3",
      ["-u", LIBRARY_LEFTOVERS_SCRIPT, tmdbId, offset, size],
      {
        cwd: BACKEND_DIR,
        env: {
          ...process.env,
          QBIT_URL,
          QBIT_USER,
          QBIT_PASS,
          TRACKER_URL
        },
        stdio: ["ignore", "pipe", "pipe"]
      }
    );

    let stdout = "";
    let stderr = "";

    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stdout.on("data", chunk => { stdout += chunk; });
    child.stderr.on("data", chunk => { stderr += chunk; });

    child.on("error", error => {
      console.error("Could not start the other-sources pager:", error);
      reply(500, "Could not page through the other-sources listing.");
    });

    child.on("close", code => {
      if (res.writableEnded || res.destroyed) return;

      if (code !== 0) {
        console.error("Other-sources paging failed:", stderr);
        reply(502, stderr.trim() || "Could not page through the other-sources listing.");
        return;
      }

      try {
        JSON.parse(stdout);
        res.writeHead(200, {
          "Content-Type": "application/json; charset=utf-8",
          "Cache-Control": "no-store"
        });
        res.end(stdout);
      } catch {
        console.error("Other-sources pager returned invalid JSON:", stdout);
        reply(502, "The other-sources pager returned an invalid response.");
      }
    });

    return;
  }

const downloadMatch =
    req.method === "GET" && req.url.match(/^\/download\/(\d+)(?:\?.*)?$/);

  if (downloadMatch) {
    const torrentId = downloadMatch[1];
    const requestUrl = new URL(req.url, `http://${req.headers.host || "localhost"}`);
    const type = requestUrl.searchParams.get("type");
    const name = requestUrl.searchParams.get("name") || "";
    const season = requestUrl.searchParams.get("season") || "";
    const item = requestUrl.searchParams.get("item") || "";
    const unit = requestUrl.searchParams.get("unit") || "";
    const title = requestUrl.searchParams.get("title") || "";

    if (item && !/^[12]\.\d+$/.test(item)) {
      return reply(400, "Invalid item ID");
    }

    if (unit && !/^(movie|season|special|episode)-\d+-\d+$/.test(unit)) {
      return reply(400, "Invalid unit");
    }

    const validTypes = new Set(["movie", "anime_movie", "show", "anime"]);
    if (!validTypes.has(type)) {
      return reply(400, "Invalid or missing torrent type");
    }

    const isSeries = type === "show" || type === "anime";
    if (isSeries && (!name.trim() || !season)) {
      return reply(400, "Show downloads require a name and season");
    }

    if (isSeries && season !== "special" && !/^\d+$/.test(season)) {
      return reply(400, "Invalid season");
    }

    const linkPath = path.join(TORRENT_CACHE_DIR, `${torrentId}.json`);
    const torrentPath = path.join(TORRENT_CACHE_DIR, `${torrentId}.torrent`);

    const runDownloader = () => {
      const args = [
        "-u",
        TORRENT_DOWNLOADER_SCRIPT,
        torrentPath,
        type
      ];

      if (name) args.push("--name", name);
      if (season) args.push("--season", season);
      if (item) args.push("--item", item);
      if (unit) args.push("--unit", unit);
      if (title) args.push("--title", title.slice(0, 200));

      const child = spawn("python3", args, {
        cwd: BACKEND_DIR,
        env: {
          ...process.env,
          QBIT_URL,
          QBIT_USER,
          QBIT_PASS
        },
        stdio: ["ignore", "pipe", "pipe"]
      });

      let stdout = "";
      let stderr = "";

      child.stdout.setEncoding("utf8");
      child.stderr.setEncoding("utf8");
      child.stdout.on("data", (chunk) => { stdout += chunk; });
      child.stderr.on("data", (chunk) => { stderr += chunk; });

      child.on("error", (error) => {
        console.error("Could not start torrent downloader:", error);
        reply(500, "Could not start the torrent downloader");
      });

      child.on("close", (code) => {
        if (res.destroyed || res.writableEnded) return;

        if (code === 0) {
          reply(200, stdout.trim() || "Torrent sent to qBittorrent.");
        } else {
          console.error("Torrent downloader failed:", stderr);
          reply(500, stderr.trim() || "The torrent downloader failed");
        }
      });
    };

    fs.access(torrentPath, fs.constants.R_OK, (cachedError) => {
      if (!cachedError) return runDownloader();

      fs.readFile(linkPath, "utf8", async (linkError, text) => {
        if (linkError) {
          return reply(404, "No cached download link for this torrent");
        }

        try {
          const cached = JSON.parse(text);
          await fs.promises.mkdir(TORRENT_CACHE_DIR, { recursive: true });
          await fetchTorrentFile(cached.url, torrentPath);
          runDownloader();
        } catch (error) {
          console.error(`Torrent download failed for ${torrentId}:`, error.message);
          reply(502, "The server could not download this torrent");
        }
      });
    });

    return;
  }

  const torrentFileMatch =
    req.method === "GET" && req.url.match(/^\/torrent-file\/(\d+)(?:\?.*)?$/);

  if (torrentFileMatch) {
    const torrentId = torrentFileMatch[1];
    const torrentPath = path.join(TORRENT_CACHE_DIR, `${torrentId}.torrent`);
    const linkPath = path.join(TORRENT_CACHE_DIR, `${torrentId}.json`);

    (async () => {
      try {
        await fs.promises.mkdir(TORRENT_CACHE_DIR, { recursive: true });

        try {
          await fs.promises.access(torrentPath, fs.constants.R_OK);
        } catch {
          const text = await fs.promises.readFile(linkPath, "utf8");
          const cached = JSON.parse(text);
          await fetchTorrentFile(cached.url, torrentPath);
        }

        const requestUrl = new URL(req.url, `http://${req.headers.host || "localhost"}`);
        const name = (requestUrl.searchParams.get("name") || "")
          .normalize("NFKC")
          .replace(/[<>:"/\\|?*\x00-\x1F]/g, "")
          .replace(/\s+/g, " ")
          .trim()
          .replace(/[. ]+$/g, "")
          .slice(0, 150);

        const season = requestUrl.searchParams.get("season");
        const baseName = name || `torrent-${torrentId}`;
        const label = season
          ? `${baseName} - ${season === "special" ? "Specials" : `Season ${season}`}`
          : baseName;

        const safeFallback = label.replace(/[^\x20-\x7E]/g, "_").replace(/["\\]/g, "_");
        const encodedFilename = encodeURIComponent(`${label}.torrent`);

        res.setHeader(
          "Content-Disposition",
          `attachment; filename="${safeFallback}.torrent"; filename*=UTF-8''${encodedFilename}`
        );

        const stat = await fs.promises.stat(torrentPath);
        res.writeHead(200, {
          "Content-Type": "application/x-bittorrent",
          "Content-Length": stat.size,
          "X-Content-Type-Options": "nosniff"
        });

        const stream = fs.createReadStream(torrentPath);
        let cleanedUp = false;
        const cleanupTorrent = () => {
          if (cleanedUp) return;
          cleanedUp = true;
          // Record the info-hash in the grading cache, then drop the file.
          const recorder = spawn(
            "python3",
            ["-u", path.join(__dirname, "torrent_hash.py"), torrentPath],
            { cwd: BACKEND_DIR, stdio: ["ignore", "ignore", "pipe"] }
          );
          recorder.on("error", () => {
            fs.unlink(torrentPath, () => {});
          });
          recorder.on("close", () => {
            fs.unlink(torrentPath, () => {});
          });
        };
        stream.once("end", cleanupTorrent);
        stream.once("error", cleanupTorrent);
        stream.once("close", cleanupTorrent);
        stream.pipe(res);
      } catch (error) {
        console.error(`Could not serve torrent ${torrentId}:`, error.message);
        reply(404, "Could not retrieve this torrent file.");
      }
    })();

    return;
  }

  if (req.method !== "POST" || req.url !== "/run") {
    return reply(404, "Not found");
  }


  let body = "";
  let bodyBytes = 0;

  req.on("data", (chunk) => {
    bodyBytes += chunk.length;

    if (bodyBytes > MAX_BODY_BYTES) {
      reply(413, "Request body too large");
      req.destroy();
      return;
    }

    body += chunk.toString("utf8");
  });

  req.on("end", async () => {
    if (res.destroyed || res.writableEnded) return;

    let input;
    try {
      input = JSON.parse(body);
    } catch {
      return reply(400, "Invalid JSON");
    }

    const queryId =
      typeof input.queryId === "string" ? input.queryId.trim() : "";

    if (!queryId) {
      return reply(400, "Query ID is required");
    }

    const unlockPicker = await acquirePickerLock();

    if (res.destroyed || res.writableEnded) {
      unlockPicker();
      return;
    }

    console.log(`[PICKER START] queryId=${queryId}`);

    const child = spawn("python3", ["-u", PYTHON_SCRIPT, queryId], {
      cwd: BACKEND_DIR,
      env: {
        ...process.env,
        TRACKER_URL,
        TRACKER_API_KEY,
        SEERR_URL,
        SEERR_API_KEY,
        TMDB_READ_ACCESS_TOKEN,
        QBIT_URL,
        QBIT_USER,
        QBIT_PASS
      },
      stdio: ["ignore", "pipe", "pipe"]
    });

    let stderr = "";
    let timedOut = false;

    const timer = setTimeout(() => {
      timedOut = true;
      child.kill("SIGKILL");
    }, TIMEOUT_MS);

    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");

    child.stdout.on("data", (chunk) => {
      if (res.destroyed) return;

      if (!res.headersSent) {
        res.writeHead(200, {
          "Content-Type": "text/plain; charset=utf-8",
          "Cache-Control": "no-cache, no-transform",
          "X-Accel-Buffering": "no"
        });
        res.flushHeaders();
      }

      res.write(chunk);
    });

    child.stderr.on("data", (chunk) => {
      stderr += chunk;
    });

    child.on("error", (err) => {
      clearTimeout(timer);
      unlockPicker();
      console.error("Could not start Python script:", err);
      reply(500, "Could not start the Python script");
    });

    child.on("close", (code) => {
      clearTimeout(timer);
      unlockPicker();
      console.log(`[PICKER END] queryId=${queryId} code=${code}`);

      if (res.destroyed) return;

      if (!res.headersSent) {
        const status = code === 0 && !timedOut ? 200 : timedOut ? 504 : 500;
        res.writeHead(status, {
          "Content-Type": "text/plain; charset=utf-8",
          "Cache-Control": "no-cache, no-transform",
          "X-Accel-Buffering": "no"
        });
      }

      if (timedOut) {
        res.write(`\nThe query timed out after ${TIMEOUT_MS / 1000} seconds; the tracker request pacing makes long listings slow, but a hung tracker connection also causes this.`);
      } else if (code !== 0) {
        console.error("Python script failed:", stderr);
        const detail = stderr.trim().slice(0, 1500);
        res.write(`\nThe query failed (exit code ${code}).${detail ? `\nDetails from the query script:\n${detail}` : "\nNo output was produced; check the Node container logs."}`);
      }

      res.end();
    });

    res.on("close", () => {
      if (!res.writableEnded) {
        clearTimeout(timer);
        child.kill("SIGKILL");
      }
    });
  });
});

function startLibraryScan() {
  const child = spawn(
    "python3",
    ["-u", LIBRARY_SCAN_SCRIPT],
    {
      cwd: BACKEND_DIR,
      env: {
        ...process.env,
        JELLYFIN_URL,
        JELLYFIN_API_KEY,
        TRACKER_URL,
        TRACKER_API_KEY,
        QBIT_URL,
        QBIT_USER,
        QBIT_PASS
      },
      stdio: ["ignore", "pipe", "pipe"]
    }
  );

  child.stdout.setEncoding("utf8");
  child.stderr.setEncoding("utf8");
  child.stdout.on("data", chunk => console.log(`[LIBRARY SCAN] ${chunk}`));
  child.stderr.on("data", chunk => console.error(`[LIBRARY SCAN] ${chunk}`));

  child.on("error", error => {
    console.error("Could not start the library scan:", error);
  });

  child.on("close", code => {
    console.log(`[LIBRARY SCAN] finished with code ${code}`);
  });
}

server.listen(PORT, HOST, () => {
  console.log(`Node server listening on ${PORT}`);
  startLibraryScan();
});
