import requests


class HttpClient:

    def __init__(self, base_url):

        self.base_url = base_url.rstrip("/")

        self.session = requests.Session()

        self.session.headers.update({
            "Accept": "application/json"
        })

    def request(self, method, path, **kwargs):

        url = f"{self.base_url}/{path.lstrip('/')}"

        kwargs.setdefault("timeout", 10)

        response = self.session.request(
            method=method,
            url=url,
            **kwargs
        )

        return response

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    def put(self, path, **kwargs):
        return self.request("PUT", path, **kwargs)

    def delete(self, path, **kwargs):
        return self.request("DELETE", path, **kwargs)

    def close(self):
        self.session.close()

    def patch(self, path, **kwargs):
        return self.request("PATCH", path, **kwargs)