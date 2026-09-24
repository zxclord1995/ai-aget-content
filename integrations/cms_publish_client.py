"""
cms_publish_client.py — Этап 8 ТЗ ("Интеграции публикации: CMS API"). Публикует
финальный текст (title/meta/H1/body из block_c.json, прошедший gate E->publish)
в CMS через универсальный REST-контракт: конкретная CMS (WordPress/Bitrix/
самописная) не названа ни в ТЗ, ни в мастер-промпте, поэтому реализован общий
JSON REST-паттерн (POST на настраиваемый base_url), а не SDK конкретного вендора.

Как и AnthropicXxxClient во всех блоках A-E, HttpCmsPublishClient НЕ проверен
вживую — в этой среде нет сетевого доступа и нет реальных CMS-креденшлов. Перед
продакшен-использованием: подставить реальный base_url/api_key и прогнать хотя бы
один publish() против тестового окружения CMS.

CmsPageDates нужен freshness_dates.py (Блок E) на РЕВИЗИЯХ: при повторном проходе
страницы через 90 дней (significant_update.py) freshness-проверка должна читать
byline/footer даты из уже опубликованной страницы, а не предполагать "= дата
генерации" (это допущение верно только для первой публикации, см. docstring
agents/block_e/freshness_dates.py).
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field


class CmsPageContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page_slug: str
    title: str
    meta_description: str
    h1: str
    html_body: str = Field(..., description="Собранный HTML: lead+пассажи+FAQ+таблицы+baseline-секции")
    author_name: str | None = None
    schema_org_date_published: date | None = None
    schema_org_date_modified: date | None = None
    schema_org_json_ld: dict | None = Field(
        None,
        description=(
            "1.7 (SPEC-перестройка legalbet-text, Layer 8) — полный @graph-объект из "
            "integrations/schema_org_export.build_json_ld() (Article/FAQPage/ItemList), "
            "не только даты. Публикатор сериализует его в "
            "<script type=\"application/ld+json\"> при рендере страницы."
        ),
    )


class CmsPublishResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page_slug: str
    cms_page_id: str | None
    url: str | None
    published_at: datetime
    is_update: bool = Field(..., description="True — страница уже существовала, это ревизия, не первая публикация")


class CmsPageDates(BaseModel):
    """То, что реально хранит CMS для уже опубликованной страницы (не наш артефакт)."""

    model_config = ConfigDict(extra="forbid")

    byline_date: date | None = None
    footer_date: date | None = None
    date_modified: date | None = None


class CmsPublishClient(Protocol):
    def publish(self, content: CmsPageContent) -> CmsPublishResult: ...
    def get_page_dates(self, page_slug: str) -> CmsPageDates | None: ...


class HttpCmsPublishClient:
    """
    Реальный клиент: универсальный JSON REST — POST {base_url}/pages (upsert по
    page_slug) и GET {base_url}/pages/{page_slug}/dates. Требует реальный base_url
    и api_key под конкретную CMS проекта. НЕ проверен вживую (см. docstring модуля).
    """

    def __init__(self, base_url: str, api_key: str, timeout_s: float = 30.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout_s = timeout_s

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

    def publish(self, content: CmsPageContent) -> CmsPublishResult:
        import requests

        response = requests.post(
            f"{self._base_url}/pages",
            json=content.model_dump(mode="json"),
            headers=self._headers(),
            timeout=self._timeout_s,
        )
        response.raise_for_status()
        data = response.json()
        return CmsPublishResult(
            page_slug=content.page_slug,
            cms_page_id=data.get("id"),
            url=data.get("url"),
            published_at=datetime.now(timezone.utc),
            is_update=bool(data.get("is_update", False)),
        )

    def get_page_dates(self, page_slug: str) -> CmsPageDates | None:
        import requests

        response = requests.get(
            f"{self._base_url}/pages/{page_slug}/dates", headers=self._headers(), timeout=self._timeout_s,
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return CmsPageDates.model_validate(response.json())


class InMemoryCmsPublishClient:
    """Для тестов/локальных прогонов — тот же паттерн, что InMemoryArtifactStore."""

    def __init__(self) -> None:
        self.pages: dict[str, CmsPageContent] = {}
        self.dates: dict[str, CmsPageDates] = {}
        self.publish_calls: list[str] = []

    def publish(self, content: CmsPageContent) -> CmsPublishResult:
        self.publish_calls.append(content.page_slug)
        is_update = content.page_slug in self.pages
        self.pages[content.page_slug] = content
        now = datetime.now(timezone.utc)
        self.dates[content.page_slug] = CmsPageDates(
            byline_date=content.schema_org_date_published or now.date(),
            footer_date=content.schema_org_date_published or now.date(),
            date_modified=content.schema_org_date_modified or now.date(),
        )
        return CmsPublishResult(
            page_slug=content.page_slug, cms_page_id=f"stub-{content.page_slug}",
            url=f"https://example.invalid{content.page_slug}", published_at=now, is_update=is_update,
        )

    def get_page_dates(self, page_slug: str) -> CmsPageDates | None:
        return self.dates.get(page_slug)
