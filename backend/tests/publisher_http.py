"""Browser-style .localhost resolution for stdlib HTTP tests (no external DNS/proxy)."""
import http.client
import socket
from urllib.request import HTTPHandler, HTTPRedirectHandler, ProxyHandler, build_opener


class LoopbackConnection(http.client.HTTPConnection):
    def connect(self):
        if self.host.endswith(".localhost"):
            self._create_connection = lambda address, *args, **kwargs: socket.create_connection(
                ("127.0.0.1", address[1]), *args, **kwargs
            )
        super().connect()


class LoopbackHandler(HTTPHandler):
    def http_open(self, request):
        return self.do_open(LoopbackConnection, request)


class PreserveHeadRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, *args):
        redirected = super().redirect_request(request, *args)
        if redirected is not None and request.get_method() == "HEAD":
            redirected.method = "HEAD"
        return redirected


urlopen = build_opener(ProxyHandler({}), LoopbackHandler(), PreserveHeadRedirect()).open
