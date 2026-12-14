from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from starlette.datastructures import QueryParams

import app.mobile_first_ui as mobile_first_ui
import app.mobile_layout_state_fix as layout_state
import app.modern_ui as modern_ui
from app.storage import list_houses
from app.ui_helpers import esc


def _methods(route: Any) -> set[str]:
    return set(getattr(route, "methods", set()) or set())


def _remove_route(app: FastAPI, path: str, method: str) -> None:
    app.router.routes[:] = [
        route
        for route in app.router.routes
        if not (getattr(route, "path", "") == path and method in _methods(route))
    ]


def register_dashboard_redirect_fix(app: FastAPI) -> None:
    _remove_route(app, "/", "GET")

    @app.get("/", response_class=HTMLResponse)
    def dashboard_without_redirect_loop(request: Request) -> Response:
        raw_query = str(request.url.query or "").strip()
        saved_query = str(request.cookies.get(layout_state._COOKIE_NAME) or "").strip().lstrip("?")
        effective_query = raw_query or saved_query

        # _dashboard_state benötigt lediglich query_params. Ein Redirect ist für die
        # Wiederherstellung der Filter nicht nötig und verursacht unter HA-Ingress
        # je nach Query-Weitergabe eine Endlosschleife.
        state_request = SimpleNamespace(query_params=QueryParams(effective_query))
        sort, q, min_score, max_price, max_hwb, normalized_query = layout_state._dashboard_state(state_request)

        houses = [
            house
            for house in list_houses()
            if str(house.get("status") or "new") != "rejected"
        ]
        filtered = mobile_first_ui._filter_and_sort(
            houses,
            sort,
            q,
            min_score,
            max_price,
            max_hwb,
        )
        candidate_count = modern_ui._candidate_count()
        candidate_link = (
            f'<a class="hc-work-queue" href="search"><strong>{candidate_count} offene Suchtreffer</strong><span>Prüfen →</span></a>'
            if candidate_count else ""
        )
        sorts = (
            ("created_desc", "Neueste"), ("score_desc", "Bester Score"), ("price_asc", "Preis ↑"),
            ("price_desc", "Preis ↓"), ("created_asc", "Älteste"), ("score_asc", "Score ↑"),
            ("location_asc", "Ort A–Z"), ("hwb_asc", "HWB ↑"), ("living_desc", "Wohnfläche ↓"),
            ("plot_desc", "Grundfläche ↓"),
        )
        options = "".join(f'<option value="{key}" {"selected" if key == sort else ""}>{name}</option>' for key, name in sorts)
        filter_count = sum(v is not None for v in (min_score, max_price, max_hwb))
        body = f"""
        <div class="hc-board-heading">
          <div><h1>Hausakten</h1><p>{len(houses)} aktive Objekte</p></div>
          <a class="button" href="import">{modern_ui.icon('plus')} Inserat hinzufügen</a>
        </div>
        {candidate_link}
        <form class="hc-dashboard-filter" method="get" action="">
          <div class="hc-filter-tools">
            <input name="q" type="search" aria-label="Hausakten durchsuchen" value="{esc(q)}" placeholder="Ort, Adresse, Titel …">
            <select name="sort" aria-label="Hausakten sortieren">{options}</select>
          </div>
          <details class="card filter-panel">
            <summary><span class="filter-summary">{modern_ui.icon('settings')}<strong>Weitere Filter</strong><span class="filter-chip" {"hidden" if not filter_count else ""}>{filter_count}</span></span></summary>
            <div class="filter-body">
              <div class="filter-grid">
                <label>Maximalpreis €<input name="max_price" type="number" min="0" value="{esc(max_price if max_price is not None else '')}"></label>
                <label>Mindestbewertung<input name="min_score" type="number" min="0" max="100" value="{esc(min_score if min_score is not None else '')}"></label>
                <label>HWB maximal<input name="max_hwb" type="number" min="0" step="0.1" value="{esc(max_hwb if max_hwb is not None else '')}"></label>
              </div>
              <div class="filter-actions"><a class="button ghost" href="dashboard/reset">Zurücksetzen</a></div>
            </div>
          </details>
          <div class="hc-no-js-submit"><button type="submit">Anwenden</button></div>
        </form>
        <div class="hc-results-bar"><p class="muted results-note" aria-live="polite">{len(filtered)} von {len(houses)} Hausakten · * vorläufig</p><a href="rejected">Archiv</a></div>
        <div class="house-grid">{''.join(mobile_first_ui._house_card(house) for house in filtered) if filtered else '<div class="card empty-state"><h2>Keine passenden Hausakten</h2><p class="muted">Suche oder Filter anpassen.</p><a class="button secondary" href="dashboard/reset">Filter zurücksetzen</a></div>'}</div>
        """
        response = modern_ui.modern_layout("Hausakten", body, home_href="./")
        response.set_cookie(
            layout_state._COOKIE_NAME,
            normalized_query,
            max_age=31536000,
            path="/",
            samesite="lax",
            httponly=False,
        )
        return response
