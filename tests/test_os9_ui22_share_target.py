"""OS9-UI-22: files shared to the app when no service worker takes them land on a page that says so,
not on a bare 405."""


def test_a_share_without_the_worker_goes_back_to_the_page(client):
    r = client.post("/share-target", files={"files": ("a.jpg", b"x", "image/jpeg")}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/?shared=error"
