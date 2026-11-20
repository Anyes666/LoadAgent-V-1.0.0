"""Bootstrap known deep links at the canonical Streamlit base URL.

Only the initial document request is redirected. The app restores the requested
page through st.switch_page after the root connection has been established.
Core endpoints, WebSockets, static assets and unknown URLs are not rewritten.
"""

from urllib.parse import parse_qsl, urlencode

from starlette.responses import RedirectResponse

BOOTSTRAP_PAGE_KEY = "_loadagent_page"
PAGE_PATHS = frozenset({"plan", "dispatch", "scene", "history"})


class DeepLinkBootstrap:
    def __init__(self, app, *, base_url_path="", page_paths=PAGE_PATHS):
        self.app = app
        self.page_paths = frozenset(page_paths)
        self.base = "/" + base_url_path.strip("/") if base_url_path.strip("/") else ""

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        page = path.removeprefix(self.base + "/")
        if (
            scope["type"] == "http"
            and scope.get("method") in {"GET", "HEAD"}
            and path == self.base + "/" + page
            and page in self.page_paths
        ):
            params = [
                (k, v)
                for k, v in parse_qsl(
                    scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True
                )
                if k != BOOTSTRAP_PAGE_KEY
            ]
            params.append((BOOTSTRAP_PAGE_KEY, page))
            response = RedirectResponse(
                self.base + "/?" + urlencode(params),
                status_code=307,
                headers={"Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def restore_bootstrap_page(st, pages):
    requested = st.query_params.get(BOOTSTRAP_PAGE_KEY)
    if requested is None:
        return
    if requested not in pages:
        st.error("链接指定页面无效，未自动切换到其他页面。")
        st.stop()
    params = {
        key: st.query_params.get_all(key) for key in st.query_params if key != BOOTSTRAP_PAGE_KEY
    }
    st.switch_page(pages[requested], query_params=params)
