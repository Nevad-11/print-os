"""Without the settings of Stripe, nothing is sold and nothing changes."""
from .conftest import PASSWORD


def test_no_subscriptions(person):
    ada = person("ada")
    me = ada.me()
    assert me["billing"] is False and me["organizations"][0]["subscription"] is None
    assert ada.http.get(f"/api/organizations/{ada.org}/billing").status_code == 404
    assert ada.http.post(f"/api/organizations/{ada.org}/billing/checkout", json={"price": "price_1"}).status_code == 404
    assert ada.http.post("/api/billing/webhook", content=b"{}").status_code == 404
    assert ada.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 200


def test_payments_turned_off_while_someone_pays(app, person):
    ada = person("ada")
    with app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.subscriptions SET provider = 'stripe', provider_customer = 'cus_1', provider_status = 'active'")
    assert ada.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 503
    with app.state.service.db.tx() as c:
        c.execute("UPDATE cloud.subscriptions SET provider_status = 'canceled'")
    assert ada.http.post("/api/me/delete", json={"password": PASSWORD}).status_code == 200
