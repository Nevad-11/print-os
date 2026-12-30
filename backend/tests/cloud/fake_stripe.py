"""A stand-in for Stripe, on the loopback interface: the few calls billing.py makes, with the shapes of its documentation
(API version 2026-12-16.endive). It charges nobody and knows no card."""
import hashlib
import hmac
import itertools
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, quote, urlsplit

KEY, SECRET = "sk_test_only_for_the_tests", "whsec_only_for_the_tests"          # not secrets
MONTH = 30 * 86400


class FakeStripe:
    def __init__(self):
        self.calls, self.customers, self.subs, self.sessions, self.answers = [], {}, {}, {}, {}
        self.invoices, self.notes = {}, []
        self.prices = {"price_pro_month": self._price("price_pro_month", 1000), "price_pro_year": self._price("price_pro_year", 10000, interval="year"),
                       "price_business": self._price("price_business", 5000, tax="exclusive")}
        self.down = 0               # answers 500 that many times
        self.lose = None            # (method, path) whose next answer is lost
        self.asked = None           # for the browser test: POST /test/… calls it with the rest of the path
        self.before = None          # called before each answer (to change something in the middle of a request)
        self._n = itertools.count(1)
        self._lock = threading.RLock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _do(self):
                raw = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
                u = urlsplit(self.path)
                if u.path.startswith("/test/"):
                    fake.asked(u.path.removeprefix("/test/"))
                    return self._send(200, "application/json", b"{}")
                if u.path.startswith("/portal/"):
                    back = dict(parse_qsl(u.query))["to"]
                    return self._send(200, "text/html", f"<h1>Fake portal</h1><a href='{back}'>Back</a>".encode())
                if u.path.startswith("/pay/"):
                    return self._page(u.path.split("/")[2], self.command)
                given = dict(parse_qsl(raw if self.command == "POST" else u.query))
                if fake.before:
                    fake.before(self.command, u.path)
                with fake._lock:
                    status, body = fake.answer(self.command, u.path, given, self.headers)
                    if (self.command, u.path) == fake.lose:
                        fake.lose = None
                        return self.connection.close()          # done, but nobody will know
                self._send(status, "application/json", json.dumps(body).encode())

            def _page(self, session, method):
                """What Checkout would show: the browser test presses the button."""
                x = fake.sessions[session]
                if method == "POST":
                    fake.pay(session)
                    self.send_response(303)
                    self.send_header("location", x["success_url"])
                    self.send_header("content-length", "0")
                    return self.end_headers()
                self._send(200, "text/html", b"<h1>Fake checkout</h1><form method=post><button>Pay nothing</button></form>")

            def _send(self, status, kind, data):
                self.send_response(status)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(data)))
                self.send_header("request-id", "req_test")
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_DELETE = _do

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def id(self, kind):
        return f"{kind}_{next(self._n):04d}"

    @staticmethod
    def _price(name, amount, interval="month", tax="inclusive", **more):
        return {"id": name, "object": "price", "active": True, "billing_scheme": "per_unit", "currency": "eur", "livemode": False,
                "recurring": {"interval": interval, "interval_count": 1, "usage_type": "licensed"}, "tax_behavior": tax,
                "type": "recurring", "unit_amount": amount, **more}

    # ------------------------------------------------------------ the API

    def answer(self, method, path, given, headers):
        self.calls.append((method, path, given))
        if headers.get("authorization") != f"Bearer {KEY}":
            return 401, {"error": {"type": "invalid_request_error", "message": "Invalid API Key provided"}}
        assert headers.get("stripe-version") == "2026-12-16.endive"
        if self.down > 0:
            self.down -= 1
            return 500, {"error": {"type": "api_error", "message": "down"}}
        once = headers.get("idempotency-key")
        assert (method == "POST") == bool(once)
        if once in self.answers:
            before, answer = self.answers[once]
            return answer if before == (path, given) else (400, {"error": {"type": "idempotency_error"}})
        out = self._answer(method, path.removeprefix("/v1/").split("/"), given)
        if once and out[0] < 300:
            self.answers[once] = ((path, given), out)
        return out

    def _missing(self, what):
        return 404 if what else 400, {"error": {"type": "invalid_request_error", "code": "resource_missing", "param": "customer"}}

    def _answer(self, method, path, given):
        known = lambda: given.get("customer") in self.customers and not self.customers[given["customer"]].get("deleted")  # noqa: E731
        match (method, *path):
            case ("GET", "prices", p):
                return (200, self.prices[p]) if p in self.prices else self._missing(True)
            case ("POST", "customers"):
                c = {"id": self.id("cus"), "object": "customer", "livemode": False, "given": given}
                self.customers[c["id"]] = c
                return 200, c
            case ("GET", "customers", c):
                return (200, self.customers[c]) if c in self.customers else self._missing(True)
            case ("GET", "subscriptions"):
                if not known():
                    return self._missing(False)
                assert given["status"] == "all"
                mine = [x for x in self.subs.values() if x["customer"] == given["customer"]]
                return 200, {"object": "list", "has_more": False, "data": sorted(mine, key=lambda x: -x["created"])}
            case ("GET", "subscriptions", x):
                return (200, self.subs[x]) if x in self.subs else self._missing(True)
            case ("POST", "subscriptions", x):
                s = self.subs[x]
                if s["status"] in ("canceled", "incomplete_expired") or s.get("schedule"):
                    return 400, {"error": {"type": "invalid_request_error", "code": "invalid_canceled_subscription_fields"}}
                assert given["cancel_at_period_end"] == "true" and set(given) <= {"cancel_at_period_end", "cancellation_details[comment]"}
                s |= {"cancel_at_period_end": True, "cancel_at": s["items"]["data"][0]["current_period_end"]}
                return 200, s
            case ("POST", "subscription_schedules", x, "release"):
                next(s for s in self.subs.values() if s.get("schedule") == x)["schedule"] = None
                return 200, {"id": x, "status": "released"}
            case ("GET", "invoices"):
                return 200, {"object": "list", "has_more": False, "data": [i for i in self.invoices.values() if i["subscription"] == given["subscription"]]}
            case ("POST", "invoices", x, "void"):
                assert self.invoices[x]["status"] in ("open", "uncollectible")
                self.invoices[x]["status"] = "void"
                return 200, self.invoices[x]
            case ("POST", "credit_notes"):
                i, amount = self.invoices[given["invoice"]], int(given["amount"])
                if amount > i["amount_paid"] - i["post_payment_credit_notes_amount"]:
                    return 400, {"error": {"type": "invalid_request_error"}}
                assert given["refund_amount"] == given["amount"] and given["reason"] in ("duplicate", "fraudulent", "order_change", "product_unsatisfactory")
                i["post_payment_credit_notes_amount"] += amount
                self.notes.append((i["id"], amount))
                return 200, {"id": self.id("cn"), "object": "credit_note", "status": "issued", "total": amount}
            case ("DELETE", "subscriptions", x):
                if self.subs[x]["status"] in ("canceled", "incomplete_expired"):
                    return self._missing(True)
                self.subs[x]["status"] = "canceled"
                return 200, self.subs[x]
            case ("GET", "checkout", "sessions"):
                return 200, {"object": "list", "data": [x for x in self.sessions.values() if x["customer"] == given["customer"] and x["status"] == given["status"]]}
            case ("POST", "checkout", "sessions"):
                if not known():
                    return self._missing(False)
                assert given["mode"] == "subscription" and given["line_items[0][quantity]"] == "1" and given["locale"] in ("fr", "en", "es")
                assert given["line_items[0][price]"] in self.prices
                # an invoice between businesses needs them, and the amount is the one shown by the service
                assert given["billing_address_collection"] == "required" and given["tax_id_collection[enabled]"] == "true"
                assert given["customer_update[name]"] == given["customer_update[address]"] == "auto" and given["adaptive_pricing[enabled]"] == "false"
                name = self.id("cs_test")
                self.sessions[name] = {"id": name, "object": "checkout.session", "status": "open", "customer": given["customer"], "livemode": False,
                                       "price": given["line_items[0][price]"], "success_url": given["success_url"], "url": f"{self.url}/pay/{name}",
                                       "organization": given["subscription_data[metadata][organization_id]"]}
                return 200, self.sessions[name]
            case ("POST", "checkout", "sessions", x, "expire"):
                if self.sessions[x]["status"] != "open":
                    return 400, {"error": {"type": "invalid_request_error"}}
                self.sessions[x]["status"] = "expired"
                return 200, self.sessions[x]
            case ("POST", "billing_portal", "sessions"):
                if not known():
                    return self._missing(False)
                return 200, {"id": self.id("bps"), "object": "billing_portal.session", "url": f"{self.url}/portal/{given['customer']}?to={quote(given['return_url'], safe='')}"}
        raise AssertionError(f"unexpected call: {method} {path}")

    # ------------------------------------------------------------ what a customer does there

    def subscribe(self, customer, price="price_pro_month", status="active", **more):
        s = {"id": self.id("sub"), "object": "subscription", "customer": customer, "status": status, "created": int(time.time()) + len(self.subs), "livemode": False,
             "start_date": int(time.time()), "schedule": None, "cancel_at": None, "cancel_at_period_end": False,
             "items": {"object": "list", "data": [{"id": self.id("si"), "current_period_start": int(time.time()),
                                                 "current_period_end": int(time.time()) + (12 if "year" in price else 1) * MONTH, "price": self.prices[price]}]}, **more}
        self.subs[s["id"]] = s
        self.bill(s, self.prices[price]["unit_amount"], "paid" if status == "active" else "open")
        return s

    def bill(self, sub, amount, status="paid"):
        i = {"id": self.id("in"), "object": "invoice", "subscription": sub["id"], "status": status, "currency": "eur", "total": amount,
             "amount_paid": amount if status == "paid" else 0, "post_payment_credit_notes_amount": 0}
        self.invoices[i["id"]] = i
        return i

    def pay(self, session):
        x = self.sessions[session]
        assert x["status"] == "open", "this page has expired"
        x["status"] = "complete"
        return self.subscribe(x["customer"], x["price"])

    def event(self, kind, about, **more):
        return {"id": self.id("evt"), "object": "event", "type": kind, "livemode": False, "created": int(time.time()), "data": {"object": about}, **more}


def sign(body: bytes, secret: str = SECRET, at: float | None = None) -> str:
    t = str(int(at or time.time()))
    return f"t={t},v1={hmac.new(secret.encode(), t.encode() + b'.' + body, hashlib.sha256).hexdigest()},v0=ignored,destination=we_test"
