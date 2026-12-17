(() => {
  "use strict";

  const BROWSER_KEY = "doggocation_browser_id";
  const STEPS = [
    ["understand", "Understanding your trip"],
    ["hotels", "Searching for dog-friendly hotels"],
    ["rules", "Checking dog travel rules"],
    ["season", "Checking the busy season"],
    ["ranking", "Calculating prices, distances and ranking"],
    ["answer", "Writing your recommendation"],
  ];
  const TILE_COLORS = [
    ["#1668e3", "#4f9bff"],
    ["#227950", "#5cc28f"],
    ["#7a3fd1", "#b087f3"],
    ["#c0472a", "#f08a5d"],
    ["#0f7c8c", "#4cc3d1"],
    ["#8a5a00", "#e0b850"],
    ["#33416e", "#6b7fc4"],
  ];

  let browserId = localStorage.getItem(BROWSER_KEY);
  if (!browserId) {
    browserId = (crypto.randomUUID && crypto.randomUUID()) || `browser-${Date.now()}`;
    localStorage.setItem(BROWSER_KEY, browserId);
  }

  const state = {
    conversationId: null,
    reference: { origin_cities: [], regions: [] },
    payload: null,
    people: 2,
    dogs: 1,
    busy: false,
    pendingConfirmation: null,
    map: null,
    markers: null,
    timer: null,
    pastShortlists: [],
    lastStartDate: null,
  };

  const $ = (id) => document.getElementById(id);

  function esc(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function hashIndex(text, size) {
    let h = 0;
    for (const ch of String(text || "")) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
    return h % size;
  }

  function tileStyle(key) {
    const [a, b] = TILE_COLORS[hashIndex(key, TILE_COLORS.length)];
    return `background: linear-gradient(135deg, ${a} 0%, ${b} 100%);`;
  }

  function toast(message) {
    const el = $("toast");
    el.textContent = message;
    el.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add("hidden"), 4000);
  }

  function show(id, visible) {
    $(id).classList.toggle("hidden", !visible);
  }

  /* ---------- Search form ---------- */

  function addDaysIso(isoDate, days) {
    const dt = new Date(`${isoDate}T12:00:00Z`);
    if (Number.isNaN(dt.getTime())) return "";
    dt.setUTCDate(dt.getUTCDate() + days);
    return dt.toISOString().slice(0, 10);
  }

  function diffDaysIso(startIso, endIso) {
    const a = new Date(`${startIso}T12:00:00Z`);
    const b = new Date(`${endIso}T12:00:00Z`);
    if (Number.isNaN(a.getTime()) || Number.isNaN(b.getTime())) return null;
    return Math.round((b.getTime() - a.getTime()) / 86400000);
  }

  function regionPhotoUrl(regionName) {
    const target = String(regionName || "").trim().toLowerCase();
    if (!target) return "";
    const match = (state.reference.regions || []).find(
      (r) =>
        (r.name && r.name.toLowerCase() === target) ||
        (r.id && r.id.toLowerCase() === target) ||
        (r.name && target.includes(r.name.toLowerCase()))
    );
    return (match && match.image_url) || "";
  }

  function setDefaultDates() {
    const start = new Date();
    start.setDate(start.getDate() + 30);
    const startIso = start.toISOString().slice(0, 10);
    const endIso = addDaysIso(startIso, 7);
    $("startDate").value = startIso;
    $("endDate").min = addDaysIso(startIso, 1);
    $("endDate").value = endIso;
    state.lastStartDate = startIso;
  }

  function syncCheckoutToCheckin() {
    const newStart = $("startDate").value;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(newStart)) return;
    let nights = 7;
    if (state.lastStartDate && $("endDate").value) {
      const prev = diffDaysIso(state.lastStartDate, $("endDate").value);
      if (prev != null && prev >= 1 && prev <= 30) nights = prev;
    }
    $("endDate").min = addDaysIso(newStart, 1);
    $("endDate").value = addDaysIso(newStart, nights);
    state.lastStartDate = newStart;
  }

  function updateTravellersLabel() {
    $("peopleValue").textContent = state.people;
    $("dogsValue").textContent = state.dogs;
    const adults = `${state.people} adult${state.people === 1 ? "" : "s"}`;
    const dogs = `${state.dogs} dog${state.dogs === 1 ? "" : "s"}`;
    const extras = [];
    if ($("budgetInput").value) extras.push(`max ${$("budgetInput").value} EUR`);
    if ($("distanceInput").value) extras.push(`max ${$("distanceInput").value} km`);
    $("travellersBtn").textContent = [adults, dogs, ...extras].join(", ");
  }

  function populateHomeCities(cities, preferredCity) {
    const byCountry = {};
    cities.forEach((c) => {
      (byCountry[c.country] = byCountry[c.country] || []).push(c);
    });
    const select = $("homeCity");
    select.innerHTML = Object.keys(byCountry)
      .sort()
      .map(
        (country) =>
          `<optgroup label="${esc(country)}">${byCountry[country]
            .map((c) => `<option value="${esc(c.city)}|${esc(c.country)}">${esc(c.city)}</option>`)
            .join("")}</optgroup>`
      )
      .join("");
    const wanted = preferredCity || "Munich";
    const match = cities.find((c) => c.city === wanted);
    if (match) select.value = `${match.city}|${match.country}`;
  }

  function populateDestinations(regions) {
    $("destinationList").innerHTML = ["Anywhere in Europe", ...regions.map((r) => r.name)]
      .map((name) => `<option value="${esc(name)}"></option>`)
      .join("");
  }

  function renderRegionGrid(regions) {
    $("regionGrid").innerHTML = regions
      .map(
        (r) => `
        <button type="button" class="region-card" data-region="${esc(r.name)}">
          <div class="region-tile" style="${tileStyle(r.name)}">
            ${
              r.image_url
                ? `<img class="tile-photo" src="${esc(r.image_url)}" alt="${esc(r.name)}" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()" />`
                : ""
            }
            <span class="tile-scrim"></span>
            <span class="tile-label">${esc(r.name)}</span>
          </div>
          <div class="region-info">
            <div class="region-country">${esc(r.country)}</div>
            <div class="region-summary">${esc(r.summary)}</div>
          </div>
        </button>`
      )
      .join("");
    $("regionGrid")
      .querySelectorAll(".region-card")
      .forEach((card) =>
        card.addEventListener("click", () => {
          $("destinationInput").value = card.dataset.region;
          window.scrollTo({ top: 0, behavior: "smooth" });
          $("destinationInput").focus();
        })
      );
  }

  function formFields() {
    const [city, country] = ($("homeCity").value || "Munich|Germany").split("|");
    const budget = $("budgetInput").value.trim();
    const distance = $("distanceInput").value.trim();
    return {
      home_country: country,
      home_city: city,
      destination: $("destinationInput").value.trim(),
      start_date: $("startDate").value,
      end_date: $("endDate").value,
      people: state.people,
      dogs: state.dogs,
      max_budget_per_night_eur: budget ? Number(budget) : null,
      max_distance_km: distance ? Number(distance) : null,
    };
  }

  /* ---------- Progress panel ---------- */

  function startProgress(isDemo) {
    $("progressSteps").innerHTML = STEPS.map(
      ([key, label]) =>
        `<li data-step="${key}"><span class="step-dot"></span><span class="step-label">${esc(label)}</span></li>`
    ).join("");
    show("progressPanel", true);
    show("errorBanner", false);
    $("progressPanel").scrollIntoView({ behavior: "smooth", block: "nearest" });
    const started = Date.now();
    clearInterval(state.timer);
    $("progressTimer").textContent = "0:00";
    state.timer = setInterval(() => {
      const secs = Math.floor((Date.now() - started) / 1000);
      $("progressTimer").textContent = `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}`;
    }, 500);
    if (isDemo) {
      $("progressPanel").querySelector(".muted").textContent = "Loading fictional demo hotels. This only takes a moment.";
    } else {
      $("progressPanel").querySelector(".muted").textContent =
        "Live searches usually take 30 to 60 seconds. Please keep this page open.";
    }
    markStep("understand", "active", "Understanding your trip");
  }

  function markStep(step, status, label) {
    const items = [...$("progressSteps").querySelectorAll("li")];
    const idx = items.findIndex((li) => li.dataset.step === step);
    if (idx < 0) return;
    const li = items[idx];
    if (status === "active" && li.classList.contains("done")) return;
    li.classList.remove("active", "done");
    li.classList.add(status);
    li.querySelector(".step-dot").textContent = status === "done" ? "✓" : "";
    if (label) li.querySelector(".step-label").textContent = label;
  }

  function stopProgress() {
    clearInterval(state.timer);
    show("progressPanel", false);
  }

  /* ---------- Talking to the server ---------- */

  function setBusy(busy) {
    state.busy = busy;
    $("searchBtn").disabled = busy;
    $("searchBtn").textContent = busy ? "Searching..." : "Search";
    document.querySelectorAll("#refineForm button").forEach((b) => (b.disabled = busy));
  }

  async function sendTurn(message, includeForm, forceSource) {
    if (state.busy) {
      toast("Still working on your search. Please wait a moment.");
      return;
    }
    const dataSource = forceSource || ($("demoModeToggle").checked ? "demo" : "live");
    setBusy(true);
    startProgress(dataSource === "demo");

    try {
      const resp = await fetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          browser_id: browserId,
          conversation_id: state.conversationId,
          message,
          form_fields: includeForm ? formFields() : null,
          data_source: dataSource,
        }),
      });
      if (resp.status === 409) {
        toast("Still working on your previous search. Please wait for it to finish.");
        return;
      }
      if (!resp.ok || !resp.body) {
        const detail = await resp.text();
        showError(`The server answered with an error (${resp.status}). ${detail.slice(0, 200)}`);
        return;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let gotResult = false;
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let nl;
        while ((nl = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, nl).trim();
          buffer = buffer.slice(nl + 1);
          if (!line) continue;
          const event = JSON.parse(line);
          if (event.type === "started") {
            state.conversationId = event.conversation_id;
          } else if (event.type === "progress") {
            markStep(event.step, event.status, event.label);
          } else if (event.type === "result") {
            gotResult = true;
            STEPS.forEach(([key]) => markStep(key, "done"));
            state.conversationId = event.data.conversation_id;
            renderAll(event.data.answer_text, event.data.payload);
          } else if (event.type === "error") {
            gotResult = true;
            showError(event.detail || "The search could not finish.");
          }
        }
      }
      if (!gotResult) showError("The connection closed before the search finished. Please try again.");
      await loadProfile();
    } catch (err) {
      showError(`The page lost contact with the app (${err}). Check that the Terminal bridge is still open, then try again.`);
    } finally {
      stopProgress();
      setBusy(false);
    }
  }

  function showError(reason) {
    $("errorReason").textContent = reason;
    show("errorBanner", true);
    window.scrollTo({ top: $("errorBanner").offsetTop - 90, behavior: "smooth" });
  }

  /* ---------- Rendering results ---------- */

  function sourced(sv, suffix) {
    if (!sv || !sv.found || sv.value === null || sv.value === undefined || sv.value === "") {
      return '<span class="not-found">not found, check with the hotel</span>';
    }
    const link = sv.source_url
      ? ` <a href="${esc(sv.source_url)}" target="_blank" rel="noopener noreferrer">source</a>`
      : "";
    const val = Array.isArray(sv.value) ? sv.value.join(", ") : sv.value;
    return `${esc(val)}${suffix ? esc(suffix) : ""}${link}`;
  }

  function effectivePrice(item) {
    const c = item.stay_cost || {};
    if (c.total_per_night_eur != null) return c.total_per_night_eur;
    const rp = item.candidate.room_price_per_night_eur;
    return rp && rp.found ? rp.value : null;
  }

  function filteredShortlist() {
    const list = [...((state.payload && state.payload.shortlist) || [])];
    const maxPrice = Number($("priceFilter").value);
    const maxDist = Number($("distanceFilter").value);
    const priceLimited = maxPrice < Number($("priceFilter").max);
    const distLimited = maxDist < Number($("distanceFilter").max);
    const out = list.filter((item) => {
      const c = item.candidate;
      const price = effectivePrice(item);
      if (priceLimited && price != null && price > maxPrice) return false;
      if (distLimited && item.distance_km != null && item.distance_km > maxDist) return false;
      if ($("diningFilter").checked && !(c.dogs_in_dining_area && c.dogs_in_dining_area.value === true)) return false;
      if ($("trailsFilter").checked && !(c.trails_nearby && c.trails_nearby.value === true)) return false;
      return true;
    });
    const sort = $("sortSelect").value;
    const num = (v, fallback) => (v == null ? fallback : v);
    if (sort === "price") out.sort((a, b) => num(effectivePrice(a), 1e9) - num(effectivePrice(b), 1e9));
    if (sort === "distance") out.sort((a, b) => num(a.distance_km, 1e9) - num(b.distance_km, 1e9));
    if (sort === "room")
      out.sort((a, b) => num(b.candidate.room_size_sqm?.value, -1) - num(a.candidate.room_size_sqm?.value, -1));
    if (sort === "rating")
      out.sort((a, b) => num(b.candidate.traveller_rating?.value, -1) - num(a.candidate.traveller_rating?.value, -1));
    return out;
  }

  function renderHotels() {
    const all = (state.payload && state.payload.shortlist) || [];
    const list = filteredShortlist();
    const dest = state.payload?.criteria?.destination || "your destination";
    $("resultsCount").textContent = all.length
      ? `${list.length} of ${all.length} dog-friendly stays in ${dest}`
      : "";

    $("hotelList").innerHTML = list
      .map((item, idx) => {
        const c = item.candidate;
        const cost = item.stay_cost || {};
        const price = cost.total_per_night_eur;
        const priceBlock =
          price != null
            ? `<div class="price-big">${Math.round(price)} EUR</div>
               <div class="price-sub">per night incl. dog fees</div>
               <div class="price-sub">${cost.total_for_stay_eur != null ? `${Math.round(cost.total_for_stay_eur)} EUR total for ${cost.nights} nights` : ""}</div>`
            : `<div class="price-big" style="font-size:1.05rem">Price not found</div>
               <div class="price-sub">check with the hotel${cost.room_per_night_eur != null ? `<br/>room from ${Math.round(cost.room_per_night_eur)} EUR, dog fee not found` : ""}</div>`;

        const badges = [];
        badges.push(
          `<span class="badge badge-green">🐕 Dogs allowed${
            c.dogs_allowed?.source_url
              ? ` <a href="${esc(c.dogs_allowed.source_url)}" target="_blank" rel="noopener noreferrer">source</a>`
              : ""
          }</span>`
        );
        if (c.max_dogs?.found) badges.push(`<span class="badge">Up to ${esc(c.max_dogs.value)} dogs</span>`);
        if (c.dogs_in_dining_area?.found && c.dogs_in_dining_area.value) badges.push('<span class="badge">Dogs in dining area</span>');
        if (c.trails_nearby?.found && c.trails_nearby.value) badges.push('<span class="badge">Trails nearby</span>');
        if (item.outside_original_request) badges.push('<span class="badge badge-amber">outside your original request</span>');

        const rating = c.traveller_rating?.found
          ? `<div class="rating"><span class="rating-pill">${esc(c.traveller_rating.value)}</span><span class="muted">${esc(c.traveller_feedback_summary?.value || "Guest rating")}</span></div>`
          : '<div class="rating"><span class="not-found">Guest rating not found</span></div>';

        const feeBasis = c.dog_fee_basis === "per_stay" ? " per stay" : c.dog_fee_basis === "per_dog_per_night" ? " per dog per night" : "";
        const notes = (item.notes || []).filter((n) => n !== "ask the hotel about size and breed limits");

        const regionImg = regionPhotoUrl(c.region);
        const primaryImg = c.image_url || regionImg;
        const fallbackAttr =
          c.image_url && regionImg && c.image_url !== regionImg
            ? ` data-fallback="${esc(regionImg)}"`
            : "";
        return `
        <article class="hotel-card" data-idx="${idx}">
          <div class="hotel-tile" style="${tileStyle(c.region + c.name)}">
            ${
              primaryImg
                ? `<img class="tile-photo" src="${esc(primaryImg)}" alt="${esc(c.name)}" loading="lazy" referrerpolicy="no-referrer"${fallbackAttr} />`
                : ""
            }
            <span class="tile-scrim"></span>
            <span class="rank">#${idx + 1}</span>
            <span class="paw">🐾</span>
            <span class="tile-town">${esc(c.town)}</span>
          </div>
          <div class="hotel-body">
            <h3 class="hotel-name">${esc(c.name)}</h3>
            <div class="hotel-place">${esc(c.town)}, ${esc(c.region)}, ${esc(c.country)}${
              item.distance_km != null ? ` · ${Math.round(item.distance_km)} km from home` : ""
            }</div>
            <div class="badges">${badges.join("")}</div>
            ${rating}
            <ul class="detail-list">
              <li>Dog fee: ${sourced(c.dog_fee_eur, c.dog_fee_eur?.found ? ` EUR${feeBasis}` : "")}</li>
              <li>Room size: ${sourced(c.room_size_sqm, c.room_size_sqm?.found ? " m²" : "")}</li>
              <li>Dog amenities: ${sourced(c.dog_amenities)}</li>
            </ul>
            ${notes.length ? `<div class="muted small" style="margin-top:6px">${notes.map(esc).join(" · ")}</div>` : ""}
            <div class="size-breed-note">ask the hotel about size and breed limits</div>
          </div>
          <div class="hotel-price">
            <div>${priceBlock}</div>
            <div style="width:100%">
              <div class="score-label">Match score ${esc(Math.round(item.score))} / 100</div>
              <div class="score-bar"><span style="width:${Math.max(4, Math.min(100, item.score))}%"></span></div>
            </div>
            <button type="button" class="btn btn-outline inquiry-btn" data-hotel="${esc(c.name)}">Draft booking inquiry</button>
          </div>
        </article>`;
      })
      .join("");

    $("hotelList")
      .querySelectorAll("img.tile-photo")
      .forEach((img) =>
        img.addEventListener("error", () => {
          const fb = img.dataset.fallback;
          if (fb && img.src !== fb) {
            delete img.dataset.fallback;
            img.src = fb;
          } else {
            img.remove();
          }
        })
      );

    $("hotelList")
      .querySelectorAll(".inquiry-btn")
      .forEach((btn) =>
        btn.addEventListener("click", () => sendTurn(`Prepare a booking inquiry for ${btn.dataset.hotel}`, false))
      );
    renderMap(list);
  }

  function renderMap(list) {
    if ($("mapWrap").classList.contains("hidden") || typeof L === "undefined") return;
    if (!state.map) {
      state.map = L.map("map").setView([47.2, 11.5], 6);
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 18,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
      }).addTo(state.map);
      state.markers = L.layerGroup().addTo(state.map);
    }
    state.map.invalidateSize();
    state.markers.clearLayers();
    const coords = [];
    list.forEach((item, idx) => {
      const p = item.candidate.position || {};
      if (p.lat == null || p.lon == null) return;
      coords.push([p.lat, p.lon]);
      const icon = L.divIcon({
        className: "",
        html: `<div style="background:#1668e3;color:#fff;border-radius:999px;padding:3px 9px;font-weight:800;box-shadow:0 2px 6px rgba(0,0,0,.3)">${idx + 1}</div>`,
      });
      L.marker([p.lat, p.lon], { icon })
        .bindPopup(`<b>${esc(item.candidate.name)}</b><br/>${esc(item.candidate.town)} (${esc(p.precision)} position)`)
        .addTo(state.markers);
    });
    if (coords.length === 1) state.map.setView(coords[0], 11);
    else if (coords.length > 1) state.map.fitBounds(coords, { padding: [30, 30] });
  }

  function renderRules(rules) {
    if (!rules) {
      show("rulesPanel", false);
      return;
    }
    show("rulesPanel", true);
    $("rulesTitle").textContent = `Dog travel rules for ${rules.country}`;
    const parts = [];
    if (rules.builtin_summary) {
      parts.push(`<p><strong>Summary</strong> (reviewed ${esc(rules.builtin_last_reviewed || "")}): ${esc(rules.builtin_summary)}
        ${rules.builtin_official_url ? ` <a href="${esc(rules.builtin_official_url)}" target="_blank" rel="noopener noreferrer">Official source</a>` : ""}</p>`);
      if (rules.public_transport_rules) parts.push(`<p><strong>Public transport:</strong> ${esc(rules.public_transport_rules)}</p>`);
      if (rules.health_and_parasites) parts.push(`<p><strong>Health:</strong> ${esc(rules.health_and_parasites)}</p>`);
    } else {
      parts.push("<p>We have no built-in summary for this country, so please rely on the live findings and links below.</p>");
    }
    if (rules.live_findings) {
      const links = (rules.live_links || [])
        .map((u, i) => `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">link ${i + 1}</a>`)
        .join(", ");
      parts.push(`<p><strong>Live check:</strong> ${esc(rules.live_findings)} ${links ? `(${links})` : ""}</p>`);
    }
    if (rules.differences && rules.differences.length) {
      parts.push(`<div class="alert alert-warn"><strong>Differences found between sources, please check the official source:</strong><ul>${rules.differences
        .map((d) => `<li>${esc(d)}</li>`)
        .join("")}</ul></div>`);
    }
    $("rulesBody").innerHTML = parts.join("");
  }

  function renderSeason(season) {
    if (!season || !season.is_peak) {
      show("seasonAlert", false);
      return;
    }
    const chips = (season.quieter_regions || [])
      .map((r) => `<span class="chip" data-region="${esc(r)}">${esc(r)}</span>`)
      .join("");
    $("seasonAlert").innerHTML = `<strong>Busy season:</strong> ${esc(season.reason)}${chips ? `<div>Quieter options: ${chips}</div>` : ""}`;
    show("seasonAlert", true);
    $("seasonAlert")
      .querySelectorAll(".chip")
      .forEach((chip) =>
        chip.addEventListener("click", () => {
          $("destinationInput").value = chip.dataset.region;
          window.scrollTo({ top: 0, behavior: "smooth" });
        })
      );
  }

  function renderSources(links, html) {
    const has = (links && links.length) || html;
    show("sourcesPanel", Boolean(has));
    $("sourceLinksList").innerHTML = (links || [])
      .map((s) => `<li><a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title || s.url)}</a></li>`)
      .join("");
    if (html) {
      $("searchSuggestionsFrame").srcdoc = html;
      show("searchSuggestionsFrame", true);
    } else {
      show("searchSuggestionsFrame", false);
    }
  }

  function simpleMarkdown(text) {
    const lines = esc(text).split(/\r?\n/);
    const out = [];
    let inList = false;
    lines.forEach((raw) => {
      const line = raw.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/[\u2013\u2014]/g, "-");
      const bullet = line.match(/^\s*[-*]\s+(.*)$/);
      if (bullet) {
        if (!inList) {
          out.push("<ul>");
          inList = true;
        }
        out.push(`<li>${bullet[1]}</li>`);
        return;
      }
      if (inList) {
        out.push("</ul>");
        inList = false;
      }
      if (line.trim()) out.push(`<p>${line}</p>`);
    });
    if (inList) out.push("</ul>");
    return out.join("");
  }

  function renderAll(answerText, payload) {
    state.payload = payload;
    show("demoBanner", Boolean(payload.demo_banner));
    show("welcomeSection", false);

    if (payload.status === "error") {
      showError(payload.error_reason || answerText || "The search could not finish.");
      show("resultsSection", false);
      show("chooseRegionPanel", false);
      return;
    }
    show("errorBanner", false);

    if (payload.status === "choose_region") {
      show("resultsSection", false);
      show("chooseRegionPanel", true);
      $("chooseRegionList").innerHTML = (payload.region_suggestions || [])
        .map(
          (r) => `
          <div class="choose-card">
            <div class="region-tile" style="${tileStyle(r.region_name)};border-radius:10px">${esc(r.region_name)}</div>
            <div class="muted small">${esc(r.country)}${r.distance_km != null ? ` · ${Math.round(r.distance_km)} km from home` : ""}${r.is_peak ? " · busy season" : ""}</div>
            <div class="small">${esc(r.summary)}</div>
            <button type="button" class="btn btn-primary pick-region" data-region="${esc(r.region_name)}">See hotels in ${esc(r.region_name)}</button>
          </div>`
        )
        .join("");
      $("chooseRegionList")
        .querySelectorAll(".pick-region")
        .forEach((btn) =>
          btn.addEventListener("click", () => {
            $("destinationInput").value = btn.dataset.region;
            sendTurn(`Search hotels in ${btn.dataset.region}`, true);
          })
        );
      return;
    }

    show("chooseRegionPanel", false);
    show("resultsSection", true);
    $("assistantText").innerHTML = simpleMarkdown(answerText || "");
    show("nothingFoundPanel", payload.status === "nothing_found");
    $("widenOptionsList").innerHTML = (payload.widen_options || []).map((w) => `<li>${esc(w)}</li>`).join("");

    const prices = (payload.shortlist || []).map(effectivePrice).filter((p) => p != null);
    if (prices.length) {
      const maxP = Math.max(600, Math.ceil(Math.max(...prices) / 50) * 50);
      $("priceFilter").max = maxP;
      $("priceFilter").value = maxP;
      $("priceFilterValue").textContent = "any price";
    }
    renderHotels();
    renderRules(payload.rules);
    renderSeason(payload.season);
    renderSources(payload.source_links, payload.search_suggestions_html);

    if (payload.status === "needs_confirmation" && payload.pending_inquiry) {
      state.pendingConfirmation = payload.pending_inquiry;
      $("confirmDraftBody").textContent = payload.pending_inquiry.body_text;
      show("confirmModal", true);
    } else {
      state.pendingConfirmation = null;
      show("confirmModal", false);
    }
    $("resultsSection").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  /* ---------- Inquiry confirmation ---------- */

  async function handleConfirm(approved) {
    if (!state.pendingConfirmation || !state.conversationId) return;
    show("confirmModal", false);
    try {
      const resp = await fetch("/api/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          browser_id: browserId,
          conversation_id: state.conversationId,
          confirmation_id: state.pendingConfirmation.confirmation_id,
          approved,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        toast(data.detail || "Could not save the draft.");
        return;
      }
      toast(approved ? "Draft saved in your local outbox. Nothing was sent." : "Inquiry canceled. Nothing was saved.");
      renderAll(data.answer_text, data.payload);
    } catch (err) {
      toast(`Could not reach the app (${err}).`);
    }
  }

  /* ---------- Saved trips and profile ---------- */

  async function loadProfile() {
    try {
      const resp = await fetch(`/api/profile?browser_id=${encodeURIComponent(browserId)}`);
      if (!resp.ok) return;
      const data = await resp.json();
      state.pastShortlists = data.past_shortlists || [];
      if (data.profile && !state.payload) {
        const p = data.profile;
        populateHomeCities(state.reference.origin_cities, p.home_city);
        if (p.people) state.people = p.people;
        if (p.dogs) state.dogs = p.dogs;
        if (p.max_budget_per_night_eur) $("budgetInput").value = p.max_budget_per_night_eur;
        if (p.max_distance_km) $("distanceInput").value = p.max_distance_km;
        updateTravellersLabel();
      }
      renderSaved();
    } catch (err) {
      /* profile is optional */
    }
  }

  function renderSaved() {
    const box = $("pastShortlists");
    if (!state.pastShortlists.length) {
      box.textContent = "None saved yet.";
      return;
    }
    box.innerHTML = state.pastShortlists
      .map(
        (item, idx) =>
          `<button type="button" class="past-item" data-idx="${idx}"><strong>${esc(item.destination)}</strong><br/><span class="muted small">${esc(item.start_date)} to ${esc(item.end_date)} · ${item.shortlist.length} hotels</span></button>`
      )
      .join("");
    box.querySelectorAll(".past-item").forEach((btn) =>
      btn.addEventListener("click", () => {
        const entry = state.pastShortlists[Number(btn.dataset.idx)];
        show("savedDrawer", false);
        $("destinationInput").value = entry.destination;
        $("startDate").value = entry.start_date;
        $("endDate").value = entry.end_date;
        renderAll(`Your saved shortlist for ${entry.destination}.`, {
          status: "ok",
          shortlist: entry.shortlist,
          criteria: { destination: entry.destination },
          source_links: [],
          widen_options: [],
          region_suggestions: [],
        });
      })
    );
  }

  /* ---------- Wiring ---------- */

  function wire() {
    $("searchForm").addEventListener("submit", (e) => {
      e.preventDefault();
      show("travellersPopover", false);
      const dest = $("destinationInput").value.trim();
      if (!dest) {
        toast("Please tell us where you want to go.");
        $("destinationInput").focus();
        return;
      }
      if (!$("startDate").value || !$("endDate").value) {
        toast("Please pick your check-in and check-out dates.");
        return;
      }
      if ($("endDate").value <= $("startDate").value) {
        toast("Check-out must be after check-in.");
        return;
      }
      const budget = $("budgetInput").value.trim();
      const distance = $("distanceInput").value.trim();
      if ((budget && !(Number(budget) > 0)) || (distance && !(Number(distance) > 0))) {
        toast("Max price and max distance must be positive numbers, or leave them empty.");
        show("travellersPopover", true);
        return;
      }
      state.conversationId = null;
      sendTurn(`Find confirmed dog-friendly hotels in ${dest}.`, true);
    });

    $("startDate").addEventListener("change", syncCheckoutToCheckin);

    $("travellersBtn").addEventListener("click", () => $("travellersPopover").classList.toggle("hidden"));
    $("travellersDone").addEventListener("click", () => {
      updateTravellersLabel();
      show("travellersPopover", false);
    });
    document.querySelectorAll("[data-step]").forEach((btn) => {
      if (btn.tagName !== "BUTTON") return;
      btn.addEventListener("click", () => {
        const key = btn.dataset.step;
        const delta = Number(btn.dataset.delta);
        const limits = key === "people" ? [1, 8] : [1, 4];
        state[key] = Math.min(limits[1], Math.max(limits[0], state[key] + delta));
        updateTravellersLabel();
      });
    });
    document.addEventListener("click", (e) => {
      const pop = $("travellersPopover");
      if (!pop.classList.contains("hidden") && !pop.contains(e.target) && e.target !== $("travellersBtn")) {
        updateTravellersLabel();
        show("travellersPopover", false);
      }
    });

    $("refineForm").addEventListener("submit", (e) => {
      e.preventDefault();
      const text = $("refineInput").value.trim();
      if (!text) return;
      $("refineInput").value = "";
      sendTurn(text, false);
    });

    ["sortSelect", "diningFilter", "trailsFilter"].forEach((id) => $(id).addEventListener("change", renderHotels));
    $("priceFilter").addEventListener("input", () => {
      const v = Number($("priceFilter").value);
      $("priceFilterValue").textContent = v >= Number($("priceFilter").max) ? "any price" : `${v} EUR`;
      renderHotels();
    });
    $("distanceFilter").addEventListener("input", () => {
      const v = Number($("distanceFilter").value);
      $("distanceFilterValue").textContent = v >= Number($("distanceFilter").max) ? "any distance" : `${v} km`;
      renderHotels();
    });

    $("mapToggle").addEventListener("click", () => {
      const wrap = $("mapWrap");
      wrap.classList.toggle("hidden");
      $("mapToggle").textContent = wrap.classList.contains("hidden") ? "Show map" : "Hide map";
      renderMap(filteredShortlist());
    });

    $("showDemoBtn").addEventListener("click", () => {
      $("demoModeToggle").checked = true;
      sendTurn("Show fictional demo data for this trip.", true, "demo");
    });
    $("approveConfirmBtn").addEventListener("click", () => handleConfirm(true));
    $("cancelConfirmBtn").addEventListener("click", () => handleConfirm(false));

    $("savedTripsBtn").addEventListener("click", () => {
      renderSaved();
      show("savedDrawer", true);
    });
    $("closeSavedBtn").addEventListener("click", () => show("savedDrawer", false));

    $("forgetBtn").addEventListener("click", async () => {
      if (!confirm("Delete your saved trips and preferences from this app?")) return;
      const resp = await fetch("/api/forget", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ browser_id: browserId }),
      });
      if (!resp.ok) {
        toast("Could not delete your data. Please try again.");
        return;
      }
      const res = await resp.json();
      browserId = res.new_browser_id;
      localStorage.setItem(BROWSER_KEY, browserId);
      state.conversationId = null;
      state.payload = null;
      state.pastShortlists = [];
      show("resultsSection", false);
      show("chooseRegionPanel", false);
      show("errorBanner", false);
      show("welcomeSection", true);
      toast("Your saved data was deleted.");
    });
  }

  async function bootstrap() {
    setDefaultDates();
    updateTravellersLabel();
    wire();
    try {
      const ref = await fetch("/api/reference");
      if (ref.ok) {
        state.reference = await ref.json();
        populateHomeCities(state.reference.origin_cities, "Munich");
        populateDestinations(state.reference.regions);
        renderRegionGrid(state.reference.regions);
      }
      const health = await fetch("/api/health");
      if (health.ok && (await health.json()).data_source === "demo") $("demoModeToggle").checked = true;
    } catch (err) {
      showError("The page cannot reach the app. Check that the Terminal bridge is open, then refresh.");
    }
    await loadProfile();
  }

  window.addEventListener("error", (ev) => {
    const msg = ev && ev.message ? ev.message : "Unexpected page error";
    if ($("errorBanner") && $("errorReason")) showError(`The page ran into an error: ${msg}. Please refresh.`);
  });
  window.addEventListener("unhandledrejection", (ev) => {
    const msg = ev && ev.reason ? String(ev.reason) : "Unexpected network error";
    if ($("errorBanner") && $("errorReason")) showError(`The page ran into an error: ${msg}. Please refresh.`);
  });

  window.addEventListener("DOMContentLoaded", bootstrap);
})();
