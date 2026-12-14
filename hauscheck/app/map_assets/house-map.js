(() => {
  "use strict";
  const get = id => document.getElementById(id);
  const items = JSON.parse(get("hc-map-data").textContent);
  const price = get("hc-max-price");
  const status = get("hc-map-status");
  const withMap = get("hc-map-with");
  const missing = get("hc-map-missing");
  const fitButton = get("hc-map-fit");
  const mapNode = get("hc-house-map");
  const number = new Intl.NumberFormat("de-AT", {maximumFractionDigits: 1});
  const sorted = [...items].sort((a, b) => (a.price ?? Infinity) - (b.price ?? Infinity) || a.title.localeCompare(b.title, "de"));
  for (const item of sorted) item.points = [];
  let map;
  let markers;
  let userMoved = false;
  let pending = items.filter(item => item.address).length;
  let failures = 0;
  let tileWarning = false;
  const pins = new Map();

  function node(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text) n.textContent = text;
    return n;
  }

  function detail(item, inPopup = false) {
    const href = "houses/" + encodeURIComponent(item.id);
    const el = node("article", "hc-map-object");
    if (inPopup && item.cover_media_id) {
      const photo = node("a", "hc-map-photo");
      photo.href = href;
      photo.setAttribute("aria-label", "Hausakte öffnen: " + item.address);
      const img = node("img");
      img.alt = "Titelbild";
      img.decoding = "async";
      img.addEventListener("error", () => photo.remove(), {once: true});
      img.src = "media/" + encodeURIComponent(item.cover_media_id);
      photo.append(img);
      el.append(photo);
    }
    const address = node("div", "hc-map-address", item.address || item.location || "Standort unbekannt");
    if (inPopup) {
      el.append(address);
    } else {
      const title = node("a", "hc-map-title", item.title);
      title.href = href;
      el.append(title, address);
    }
    const facts = [item.price_text];
    if (Number.isFinite(item.area) && item.area > 0) facts.push(number.format(item.area) + " m²");
    if (Number.isFinite(item.score)) facts.push(item.score + "/100" + (item.provisional ? " vorläufig" : ""));
    el.append(node("div", "hc-map-facts", facts.join(" · ")));
    if (inPopup && item.address) {
      const maps = node("a", "hc-map-external", "Google Maps ↗");
      const query = /(?:Österreich|Austria)/i.test(item.address) ? item.address : item.address + ", Österreich";
      maps.href = "https://www.google.com/maps/search/?api=1&query=" + encodeURIComponent(query);
      maps.target = "_blank";
      maps.rel = "noopener noreferrer";
      const links = node("div", "hc-map-popup-links");
      const open = node("a", "hc-map-open", "Zur Hausakte");
      open.href = href;
      links.append(open, maps);
      el.append(links);
    }
    return el;
  }

  function filtered() {
    const limit = price.valueAsNumber;
    return sorted.filter(h => !Number.isFinite(limit) || (h.price !== null && h.price <= limit));
  }

  function fit() {
    if (!map || !pins.size) return;
    map.fitBounds(L.latLngBounds(Array.from(pins.values(), marker => marker.getLatLng())),
      {padding: [44, 44], maxZoom: 16, animate: false});
  }

  function render() {
    const active = filtered();
    withMap.replaceChildren();
    missing.replaceChildren();
    if (markers) markers.clearLayers();
    pins.clear();
    const groups = new Map();
    for (const item of active) {
      if (!item.points.length) {
        const card = detail(item);
        if (!item.address) card.append(node("small", "hc-map-note", "Keine bestätigte Adresse"));
        else if (item.failed) card.append(node("small", "hc-map-note", "Adressregister nicht erreichbar"));
        else if (!item.done && map) card.append(node("small", "hc-map-note", "Kartenpunkt wird gesucht …"));
        else if (map) card.append(node("small", "hc-map-note", "Kein eindeutiger Punkt im Adressregister"));
        missing.append(card);
        continue;
      }
      const card = detail(item);
      const focus = node("button", "hc-map-focus", "Auf Karte zeigen");
      focus.type = "button";
      focus.onclick = () => {
        const [lat, lng] = item.points[0];
        userMoved = true;
        mapNode.scrollIntoView({block: "nearest"});
        map.setView([lat, lng], Math.max(map.getZoom(), 15), {animate: false});
        pins.get(pointKey(item.points[0]))?.openPopup();
      };
      card.append(focus);
      withMap.append(card);
      for (const point of item.points) {
        const key = pointKey(point);
        if (!groups.has(key)) groups.set(key, {point, entries: []});
        groups.get(key).entries.push(item);
      }
    }
    for (const [key, {point, entries}] of groups) {
      const first = entries[0];
      const shortPrice = first.price ? number.format(first.price / 1000) + " T€" : "Preis a. A.";
      const badge = node("span", "hc-price-pin", shortPrice + (entries.length > 1 ? " +" + (entries.length - 1) : ""));
      const html = L.divIcon({className: "hc-map-marker", html: badge, iconSize: [92, 40], iconAnchor: [46, 40], popupAnchor: [0, -37]});
      const marker = L.marker(point, {icon: html, title: entries.map(h => h.title + " · " + h.price_text).join(" / ")});
      marker.bindPopup(() => {
        const popup = node("div", "hc-map-popup");
        for (const item of entries) popup.append(detail(item, true));
        return popup;
      }, {
        maxWidth: Math.min(230, Math.max(130, mapNode.clientWidth - 104)),
        minWidth: 130,
        maxHeight: Math.min(240, Math.max(115, mapNode.clientHeight - 106)),
        autoPanPaddingTopLeft: L.point(48, 10),
        autoPanPaddingBottomRight: L.point(10, 12)
      }).addTo(markers);
      marker.getElement()?.setAttribute("aria-label", marker.options.title);
      pins.set(key, marker);
    }
    const shown = active.filter(item => item.points.length).length;
    const unplaced = active.length - shown;
    get("hc-map-without").hidden = !unplaced;
    get("hc-map-without").querySelector("summary").textContent = unplaced + " Hausakten ohne Kartenpunkt";
    fitButton.disabled = !pins.size;
    status.textContent = !map ? "Karte konnte nicht geladen werden. Die Hausakten stehen unten."
      : shown + " von " + active.length + " Hausakten auf der Karte"
      + (pending ? " · Standortabgleich läuft …" : "")
      + (failures ? " · Einige Adressen konnten nicht abgefragt werden." : "")
      + (tileWarning ? " · Hintergrundkarte lädt nicht vollständig." : "");
  }

  const pointKey = ([lat, lng]) => lat.toFixed(5) + "," + lng.toFixed(5);

  if (window.L) {
    map = L.map(mapNode, {scrollWheelZoom: false, maxZoom: 20}).setView([46.71, 15.26], 11);
    markers = L.layerGroup().addTo(map);
    let tileErrors = 0;
    L.tileLayer("https://mapsneu.wien.gv.at/basemap/geolandbasemap/normal/google3857/{z}/{y}/{x}.png", {
      minZoom: 7, maxNativeZoom: 19, maxZoom: 20, noWrap: true,
      attribution: '<a href="https://basemap.at/" target="_blank" rel="noopener noreferrer">basemap.at</a> · CC BY 4.0',
      bounds: [[46.29, 9.40], [49.11, 17.30]], referrerPolicy: "no-referrer"
    }).on("tileerror", () => {
      if (++tileErrors === 4) {
        tileWarning = true;
        status.textContent += " · Hintergrundkarte lädt nicht vollständig.";
      }
    }).addTo(map);
    L.control.scale({imperial: false}).addTo(map);
    mapNode.addEventListener("pointerdown", () => { userMoved = true; });
    mapNode.addEventListener("keydown", () => { userMoved = true; });
  } else {
    mapNode.hidden = true;
    get("hc-map-without").open = true;
  }
  fitButton.onclick = fit;
  price.addEventListener("input", () => { render(); fit(); });
  render();

  async function resolve(item) {
    try {
      const response = await fetch("map/point/" + encodeURIComponent(item.id), {cache: "no-store"});
      if (!response.ok) throw new Error("Address lookup unavailable");
      const data = await response.json();
      item.points = data.points.filter(p => Array.isArray(p) && p.length === 2 && p.every(Number.isFinite));
    } catch {
      failures++;
      item.failed = true;
    } finally {
      item.done = true;
      pending--;
    }
  }

  // Bounded parallel lookup; show early matches and fit again after the full batch.
  async function load() {
    const queue = items.filter(h => h.address);
    let started = false;
    while (queue.length) {
      await Promise.all(queue.splice(0, 5).map(resolve));
      const open = markers.getLayers().find(marker => marker.isPopupOpen());
      const keep = open && pointKey([open.getLatLng().lat, open.getLatLng().lng]);
      render();
      if (keep) pins.get(keep)?.openPopup();
      if (!userMoved && (!started || !pending) && pins.size) {
        fit();
        started = true;
      }
    }
    if (!pins.size) get("hc-map-without").open = true;
  }
  if (map) load();
})();
