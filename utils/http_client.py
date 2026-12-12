import requests
import logging
import time


logger = logging.getLogger(__name__)


class HttpClient:

    def __init__(self, base_url, timeout=10):

        # 基础地址
        self.base_url = base_url.rstrip("/")

        # 默认超时时间
        self.timeout = timeout

        # 创建 Session
        self.session = requests.Session()

        # 默认请求头
        self.session.headers.update({
            "Accept": "application/json"
        })

    # =================================
    # Token 管理
    # =================================

    def set_token(self, token):

        self.session.headers.update({
            "Authorization": f"Bearer {token}"
        })

    def clear_token(self):

        self.session.headers.pop(
            "Authorization",
            None
        )

    # =================================
    # HTTP 核心请求方法
    # =================================

    def request(self, method, path, **kwargs):

        # 拼接完整 URL
        url = f"{self.base_url}/{path.lstrip('/')}"

        # 设置默认超时时间
        kwargs.setdefault("timeout", self.timeout)

        # 记录请求开始时间
        start_time = time.perf_counter()

        logger.info(
            "请求开始 | %s | %s",
            method.upper(),
            url
        )

        try:

            response = self.session.request(
                method=method,
                url=url,
                **kwargs
            )

            # 计算请求耗时
            elapsed = time.perf_counter() - start_time

            logger.info(
                "请求完成 | 状态码：%s | 耗时：%.3fs",
                response.status_code,
                elapsed
            )

            return response

        except requests.RequestException:

            logger.exception(
                "HTTP 请求异常 | %s | %s",
                method.upper(),
                url
            )

            raise

    # =================================
    # GET
    # =================================

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    # =================================
    # POST
    # =================================

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    # =================================
    # PUT
    # =================================

    def put(self, path, **kwargs):
        return self.request("PUT", path, **kwargs)

    # =================================
    # DELETE
    # =================================

    def delete(self, path, **kwargs):
        return self.request("DELETE", path, **kwargs)

    # =================================
    # PATCH
    # =================================

    def patch(self, path, **kwargs):
        return self.request("PATCH", path, **kwargs)

    # =================================
    # 关闭连接
    # =================================

    def close(self):

        self.session.close()

        logger.info("HTTP 客户端连接已关闭")