# HausCheck Geo Browser

Separate, ingress-only Home Assistant app. Set a random API token in the configuration.
No host network, no host port, no Home Assistant API access and no mounted shares.

Google Maps / Street View: normal official links without API key, opened in the user's browser.
No Google panorama screenshots, scraping or AI image extraction; see Google's Geo Guidelines:
https://about.google/brand-resource-center/products-and-services/geo-guidelines/

Automated image sources: basemap.at OGD CC BY 4.0 (aerial and road map), KartaView
public processed photos CC BY-SA 4.0. Attribution and source included. No persistent image storage.

## HA-MCP

App slug depends on repository prefix, normally 01c80471_geo_browser.
All /api routes require Authorization: Bearer <configured token>. Never log it.

- GET /api/health
- GET /api/links?lat=46.6953076&lng=15.2798332
- GET /api/aerial?lat=46.6953076&lng=15.2798332&zoom=18&layer=orthofoto
- GET /api/aerial?lat=...&lng=...&zoom=18&layer=map
- GET /api/street/nearby?lat=...&lng=...&radius=250
- GET /api/street/photo/{photo_id}
- GET /api/image/{image_id}?offset=0 ; concatenate Base64 data until next_offset null (12k bytes aligned).
  Pass result as a JPEG to the model; do not dump Base64 as text. IDs expire after 10 minutes.
  Provider failure or missing coverage is not evidence that a site is quiet.

## 0.2.0: On-demand browser viewport

GET /api/browser/view?lat=46.6953076&lng=15.2798332&mode=street&heading=0&pitch=0&fov=80 opens the ordinary documented Google Maps URL in an isolated Chromium browser, without an API key. mode=satellite opens the satellite map. Requires the same Bearer token as other routes. The viewport includes UI and attribution and is transferred via existing temporary image chunks. No bulk downloads, Google tile API, login, acceptance of optional cookies, persistent full browser profile or scheduled Google image analysis. The endpoint fails closed if Chromium sandboxing is unavailable. A screenshot is not evidence that a panorama is available. The earlier reference to Google links only applies to the scheduled analysis; the new route is for manually requested browser viewing. Google Geo Guidelines restrictions still apply.

## 0.2.1
On the genuine Google consent page only, click the normal “Alle ablehnen”/“Reject all” button. Persist only secure Google SOCS/CONSENT cookies in /data/geo_browser/consent.json (private permissions), never login or tracking cookies. Load them in a fresh isolated context. If rejection fails, report the remaining dialog instead of bypassing it. Browser responses include consent_action, consent_saved and consent_restored. Delete the consent file to reset the choice.

## 0.2.2: Interactive coverage
Use mode=coverage to open a normal Google road map and click the visible Street View control (or Layers > Street View). The viewport shows the provider's coverage UI if available. A subsequent single request may specify select_x and select_y in the original 1100x740 viewport to click one user-selected visible point. It opens a fresh browser context with the same map parameters; map layout may change, so visually confirm the result. No automatic scanning or extraction of Google's coverage data. The response distinguishes explicit no-street-view messages from unverified street views and unavailable coverage controls. GET /api/preview/{image_id} provides a <=18 KB JPEG for quick viewport inspection; convert preview pixel coordinates to original dimensions before selecting. Existing full-resolution chunk route remains unchanged.

## 0.2.3: Rendering diagnostics
The on-demand browser waits an additional bounded 8 seconds for a blank street viewport (render_wait=0..12). Rendering status distinguishes blank center, explicit Google UI message and nonblank unverified viewport. Diagnostics include WebGL availability and bounded lists of blocked hostnames, request failure reasons and HTTP status codes. No request URLs, headers, cookies, or response bodies are logged. A visible viewport is not confirmation of the correct location. Chromium sandbox and domain restrictions remain enabled.

## 0.2.4: Browser compatibility diagnostic
An explicitly requested headed=true runs Chromium normally in an isolated Xvfb virtual display, with unchanged sandbox and domain policy. No automatic retry across browser modes, no spoofed browser identity or proxy. Optional pano=<ID from visible Maps UI> uses the documented Maps URL parameter, in street mode only. Blank results accompanied by provider HTTP 401/403 or 5xx are flagged as provider_access_denied or provider_error, not as missing coverage. A provider refusal is not automatically retried. The browser link can be opened manually; no alternate tile endpoint is used.

## 0.2.5: BEV cadastre
Authenticated GET /api/cadastre/point?lat=47&lng=15 calls the publicly documented BEV location information API (longitude,latitude). GET /api/cadastre/wms?lat=47&lng=15 queries the public DKM_GST WMS for a point. Both have fixed upstream URLs and bounded JSON results. No owner search. Verify source date, parcel identity and official area, and remember that a sale may comprise multiple parcels. No match is not proof of absence. API reference: https://www.bev.gv.at/Services/Geoinformationsdienste/Services/Katasterservice.html

## 0.2.6
GET /api/cadastre/parcel?kg=61112&gnr=640%2F3 fetches public BEV parcel details by cadastral municipality and parcel identifier. Sum the reported usage areas when complete, and retain source attributes. Does not query ownership. A matching area does not independently confirm a listing's address.

## 0.2.7: Parcel area search
GET /api/cadastre/search-area?lat=46.68925&lng=15.24915&area_m2=1461&radius_m=120&step_m=30&tolerance_pct=10&offset=0&limit=8&buildings_only=true. Follow next_offset until null; merge candidates by kg/gnr and sort by absolute difference_m2. An exact match is only a candidate, not address confirmation. Bounded circular grid (25–250 m radius, 15–75 m spacing, maximum 12 points per call), short in-memory parcel-detail cache, error and empty-point reporting. Sampling can miss small or irregular parcels; decrease spacing or shift the center for additional targeted searches. No ownership query, no persistent external records. Sources are the live official BEV point and parcel endpoints.
