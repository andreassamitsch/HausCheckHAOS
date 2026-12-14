"""Visual layer for the shared HausCheck shell and primary workflows."""

WORKSPACE_CSS = """
<style id="hc-workspace">
:root {
  --bg:#101719; --surface:#182225; --surface-2:#1d2a2d; --surface-3:#263538;
  --border:#34454a; --text:#edf5f2; --muted:#b0c1bf; --primary:#99dec9; --primary-strong:#286653;
}
html {scroll-padding-top:80px}
body {background:var(--bg)}
.app-header {background:#131d20f7}
.app-header-inner {max-width:var(--content)!important}
.app-brand {white-space:nowrap;letter-spacing:-.035em}
.app-brand-mark {background:#a2e3cd;color:#152e27;box-shadow:none}
.app-brand-mark svg {width:22px;height:22px}
.app-title {display:none!important}
.app-header-actions {margin-left:auto!important}
.app-main {max-width:var(--content)!important}
.card {background:var(--surface);box-shadow:none}
.card:hover {border-color:var(--border)}
.button.secondary,button.secondary {border-color:var(--border)}
.app-nav a {display:flex;align-items:center;justify-content:center;gap:7px;min-height:44px;
  padding:0 12px;color:var(--muted);text-decoration:none;font-weight:650;border-radius:12px}
.app-nav a svg {width:19px;height:19px;flex:none}
.app-nav a:hover,.app-nav a[aria-current] {background:#29433c;color:#b9efda}
.app-nav a:focus-visible, .hc-jump a:focus-visible, .hc-card-link:focus-visible,
.hc-filter-tools :focus-visible {outline:2px solid var(--primary);outline-offset:3px}
.app-header-nav {display:none;margin-left:12px}
.hc-board-heading {display:flex;align-items:center;justify-content:space-between;gap:8px;margin:6px 0 16px}
.hc-board-heading h1 {font-size:clamp(28px,5vw,39px);line-height:1.04;letter-spacing:-.045em;margin:0}
.hc-board-heading p {margin:4px 0 0;color:var(--muted);font-size:.89rem}
.hc-board-heading .button {white-space:nowrap}
.hc-work-queue {display:flex;justify-content:space-between;gap:8px;align-items:center;margin:0 0 14px;
  padding:10px 12px;color:var(--text);background:#263b34;border:1px solid #44645a;
  border-radius:12px;text-decoration:none;font-size:.88rem}
.hc-work-queue span {color:var(--primary);white-space:nowrap}
.hc-dashboard-filter {margin:0 0 13px}
.hc-filter-tools {display:grid;grid-template-columns:minmax(0,1.3fr) minmax(0,.8fr);gap:8px;align-items:stretch}
.hc-filter-tools input,.hc-filter-tools select {margin:0;min-height:44px;background:var(--surface)}
.hc-filter-tools input {width:100%}
.hc-filter-tools select {width:100%;padding-right:7px}
.hc-dashboard-filter .filter-panel {margin:8px 0 0;padding:0!important}
.hc-dashboard-filter .filter-panel>summary {min-height:44px}
.hc-dashboard-filter .filter-grid input {background:var(--bg)}
.hc-results-bar {display:flex;justify-content:space-between;align-items:center;gap:8px;margin:0 0 8px;font-size:.84rem}
.hc-results-bar .results-note {margin:0}
.hc-results-bar a {color:var(--muted);text-underline-offset:3px}
.house-grid[aria-busy="true"] {opacity:.72}
.house-card.hc-list-card {padding:0!important;overflow:hidden}
.hc-list-card .house-card-content {padding:12px;min-width:0}
.hc-list-card .house-card-media {height:auto;min-width:0;align-self:stretch}
.hc-list-card .house-card-title h3 {margin:0;display:-webkit-box;-webkit-line-clamp:2;
  -webkit-box-orient:vertical;overflow:hidden!important;font-size:1.02rem;line-height:1.21;letter-spacing:-.025em}
.hc-card-price-line {display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;margin:7px 0 0}
.hc-card-price-line strong {font-variant-numeric:tabular-nums;font-size:1.22rem;letter-spacing:-.035em}
.hc-card-price-line .pill {margin:0;white-space:nowrap}
.hc-card-location,.hc-card-facts {margin:4px 0 0;font-size:.82rem;color:var(--muted);line-height:1.3;overflow-wrap:anywhere}
.hc-card-links {display:flex;gap:7px;align-items:center;justify-content:space-between;margin-top:8px;flex-wrap:wrap}
.hc-card-links a.maps-pill {min-height:36px;margin:0;padding:4px 7px;background:transparent;
  color:#bce6d6;border-color:#516e67;font-size:.73rem;white-space:normal}
.hc-card-links .hc-card-link {color:var(--primary);font-size:.82rem;font-weight:700;min-height:36px;
  display:inline-flex;align-items:center;text-decoration:none}
.hc-card-link svg {width:16px;height:16px}
.hc-compact-actions {display:flex;gap:12px;align-items:center;flex-wrap:wrap}
.hc-compact-actions .button {min-height:43px}
.hc-detail-intro {display:grid;gap:13px;margin:0 0 12px}
.hc-detail-intro .object-heading {padding:0}
.hc-detail-intro .object-hero-meta.hc-detail-meta {position:static;background:none;padding:0;gap:7px;align-items:center}
.hc-detail-intro .object-hero-meta.hc-detail-meta .maps-pill {color:#bce6d6;background:transparent;border-color:#516e67}
.hc-detail-intro.no-image {grid-template-columns:1fr}
.hc-detail-intro.no-image .object-heading {grid-column:1}
.hc-facts-detail {margin-top:0}
#hausstandort h2 {margin-bottom:5px}
#hausstandort p {margin:5px 0}
#hausstandort .hc-accordion {margin-top:4px}
.hc-dashboard-filter[data-ux-ready] .hc-no-js-submit {display:none}
.hc-dashboard-filter .filter-chip[hidden] {display:none}
.hc-list-card .listing-no-image {height:100%;display:grid;place-items:center;color:var(--primary)}
.hc-list-card .listing-no-image svg {width:27px;height:27px;opacity:.65}
.hc-detail-intro .object-heading h1 {font-size:clamp(25px,4vw,36px);line-height:1.13}
.hc-detail-intro .object-hero {box-shadow:none}
.hc-detail-intro .object-hero img {height:clamp(210px,42vw,360px)}
.hc-detail-kicker {display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px}
.hc-detail-kicker a {min-height:38px;display:inline-flex;align-items:center;gap:6px;color:var(--primary);text-decoration:none}
.hc-detail-kicker svg {width:17px;height:17px}
.hc-detail-price {font-size:1.55rem;font-weight:800;letter-spacing:-.045em;margin:6px 0 0}
.hc-detail-facts {margin:0 0 9px;color:var(--muted);font-size:.88rem}
.hc-jump {display:flex;gap:6px;flex-wrap:wrap;margin:0 0 12px}
.hc-jump a {display:inline-flex;align-items:center;min-height:38px;padding:4px 10px;border:1px solid var(--border);
  border-radius:10px;color:var(--text);font-size:.82rem;text-decoration:none}
.hc-jump a:hover {background:var(--surface-3)}
.hc-accordion {margin:10px 0 0}
.hc-accordion>summary {cursor:pointer;font-weight:750;min-height:38px;align-content:center}
.hc-accordion[open]>summary {margin-bottom:10px}
.hc-accordion>.card {box-shadow:none}
.hc-accordion .grid {grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr))}
.hc-details-stack {display:grid;gap:11px}
.hc-source-list {display:grid;gap:9px}
.hc-detail .two-column,.hc-details-stack .grid {gap:11px}
.hc-settings-overview {display:grid;gap:10px}
.hc-settings-overview .card {display:block;text-decoration:none;color:var(--text)}
.hc-settings-overview h3 {margin:0 0 4px}
.hc-settings-overview p {margin:0;color:var(--muted)}
.hc-board-heading>a.button {flex:none}
@media(min-width:821px) {
  .app-header-nav {display:flex;gap:3px}
  .hc-filter-tools {grid-template-columns:minmax(230px,480px) minmax(165px,240px)}
  .hc-detail-intro {grid-template-columns:minmax(0,1.35fr) minmax(0,1fr);align-items:center}
  .hc-detail-intro .object-hero {grid-column:1;grid-row:1}
  .hc-detail-intro .object-heading {grid-column:2;grid-row:1}
}
@media(max-width:820px) {
  .app-header-inner {min-height:54px}
  .app-main {padding-bottom:calc(86px + env(safe-area-inset-bottom))}
  .bottom-nav.app-nav {left:0;right:0;bottom:0;padding:5px 8px calc(5px + env(safe-area-inset-bottom));
    border:0;border-top:1px solid var(--border);border-radius:0;background:#131d20f7}
  .bottom-nav.app-nav a {min-height:48px;gap:3px;font-size:.73rem;padding:0 4px}
  .hc-detail-intro .object-hero img {height:clamp(195px,48vw,318px)}
}
@media(max-width:530px) {
  .hc-list-card {display:grid!important;grid-template-columns:minmax(84px,30%) minmax(0,1fr)}
  .hc-list-card .house-card-media {aspect-ratio:auto;min-height:100%;border-radius:0}
  .hc-list-card .house-card-media img {height:100%;object-fit:cover}
  .hc-list-card .house-card-content {padding:10px 9px}
  .hc-board-heading .button {padding:8px 10px;font-size:.87rem}
  .hc-card-price-line strong {font-size:1.11rem}
}
@media(prefers-reduced-motion:reduce) {
  *,*::before,*::after {scroll-behavior:auto!important;transition:none!important}
}
</style>
"""

WORKSPACE_SCRIPT = r"""
<script id="hc-workspace-filter">
(() => {
  const form=document.querySelector('.hc-dashboard-filter');
  const grid=document.querySelector('.house-grid');
  const count=document.querySelector('.results-note');
  if (!form || !grid || !count || !window.fetch) return;
  form.dataset.uxReady='true';
  let timer=0, controller=null;
  const syncCount=()=>{
    const active=['max_price','min_score','max_hwb'].filter(key=>form.elements[key].value !== '').length;
    const chip=form.querySelector('.filter-chip');
    chip.hidden=!active; chip.textContent=String(active);
  };
  const filter=async ()=>{
    window.clearTimeout(timer);
    if (!form.reportValidity()) return;
    if (controller) controller.abort();
    const activeController=new AbortController();
    controller=activeController;
    const params=new URLSearchParams(new FormData(form));
    for (const [k,v] of [...params]) if (!v.trim()) params.delete(k);
    const target=new URL(location.href);
    target.search=params.toString();
    grid.setAttribute('aria-busy','true');
    try {
      const result=await fetch(target, {signal:activeController.signal,headers:{'Accept':'text/html'}});
      if (!result.ok) throw new Error('Filter request failed');
      const doc=new DOMParser().parseFromString(await result.text(),'text/html');
      const next=doc.querySelector('.house-grid');
      const note=doc.querySelector('.results-note');
      if (!next || !note) throw new Error('Filter result incomplete');
      if (activeController.signal.aborted) return;
      grid.replaceChildren(...next.childNodes);
      if (window.hauscheckAppUrl) {
        for (const [selector,attribute] of [['a[href]','href'],['img[src]','src'],['form[action]','action']]) {
          grid.querySelectorAll(selector).forEach(n=>n.setAttribute(attribute,window.hauscheckAppUrl(n.getAttribute(attribute))));
        }
      }
      count.textContent=note.textContent;
      history.replaceState(history.state,'',target);
      syncCount();
    } catch (error) {
      if (error.name !== 'AbortError') location.assign(target);
    } finally {
      if (controller === activeController) grid.removeAttribute('aria-busy');
    }
  };
  form.addEventListener('submit',event=>{event.preventDefault();filter();});
  form.addEventListener('input',event=>{
    window.clearTimeout(timer);
    if (event.target.tagName !== 'SELECT') timer=window.setTimeout(filter,320);
  });
  form.addEventListener('change',event=>{
    if (event.target.tagName === 'SELECT') filter();
  });
})();
</script>
"""
