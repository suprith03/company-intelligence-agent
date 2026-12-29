import asyncio
import json
import re
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

import httpx
from playwright.async_api import async_playwright

from app.services.urls import validate_public_url

MAX_TEXT = 12000
TECH = {
    "Shopify": ["cdn.shopify.com", "shopify"],
    "WordPress": ["wp-content", "wordpress"],
    "Next.js": ["_next/", "__next_data__"],
    "Stripe": ["js.stripe.com", "checkout.stripe.com"],
    "Intercom": ["intercom"],
    "HubSpot": ["hubspot", "hs-scripts"],
}


def signal(kind, url, payload=None, error=None):
    return {
        "signal_type": kind,
        "source_url": url,
        "payload_json": payload or {},
        "status": "FAILED" if error else "SUCCESS",
        "error": str(error)[:500] if error else None,
        "fetched_at": datetime.now(timezone.utc),
    }


async def safe_get(client, url):
    for _ in range(6):
        await validate_public_url(url)
        async with client.stream("GET", url, follow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["location"])
                continue
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) >= 200000:
                    break
            return (
                response.status_code,
                dict(response.headers),
                bytes(body[:200000]).decode("utf-8", "replace"),
                url,
            )
    raise ValueError("Too many redirects")


async def browser_signal(url, timeout):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            context = await browser.new_context(service_workers="block")

            async def route_request(route):
                try:
                    await validate_public_url(route.request.url)
                    await route.continue_()
                except Exception:
                    await route.abort()

            await context.route("**/*", route_request)
            page = await context.new_page()
            response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
            await page.wait_for_timeout(1200)
            title = await page.title()
            description = (
                await page.locator('meta[name="description"]').first.get_attribute("content")
                if await page.locator('meta[name="description"]').count()
                else ""
            )
            body = (await page.locator("body").inner_text(timeout=5000))[:MAX_TEXT]
            links = await page.locator("a[href]").evaluate_all(
                "els => els.slice(0,80).map(e => ({text: (e.innerText || '').trim().slice(0,100), "
                "href: e.href}))"
            )
            github_links = await page.locator('a[href*="github.com/"]').evaluate_all(
                "els => els.slice(0,20).map(e => e.href)"
            )
            keywords = [
                word
                for word in ("pricing", "enterprise", "AI", "hiring", "careers")
                if re.search(r"\b" + re.escape(word) + r"\b", body, re.I)
            ]
            status = response.status if response else None
            if (
                not response
                or status >= 400
                or re.search(
                    r"captcha|verify you are human|access denied", (title + " " + body[:500]), re.I
                )
            ):
                raise ValueError(f"Page blocked or unavailable (HTTP {status})")
            return signal(
                "browser",
                page.url,
                {
                    "title": title,
                    "description": description,
                    "visible_text": body,
                    "navigation_links": links,
                    "github_links": github_links,
                    "keywords": keywords,
                    "http_status": status,
                },
            )
        finally:
            await browser.close()


async def enrich(url: str, timeout: int = 20):
    async def browser():
        try:
            return await browser_signal(url, timeout)
        except Exception as exc:
            return signal("browser", url, error=exc)

    async def http_and_tech():
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                headers={"User-Agent": "CompanyIntelligenceBot/1.0"},
                trust_env=False,
            ) as client:
                code, headers, html, final_url = await safe_get(client, url)
                if code >= 400:
                    raise ValueError(f"HTTP {code}")
                root = f"{urlsplit(final_url).scheme}://{urlsplit(final_url).netloc}/"
                hints = {}
                for name in ("robots.txt", "sitemap.xml"):
                    try:
                        status, _, body, hint_url = await safe_get(client, urljoin(root, name))
                        hints[name] = {
                            "url": hint_url,
                            "status": status,
                            "snippet": body[:2000] if status < 400 else "",
                        }
                    except Exception as exc:
                        hints[name] = {"error": str(exc)[:200]}
                meta = signal(
                    "http_metadata",
                    final_url,
                    {
                        "http_status": code,
                        "headers": {
                            k: v[:500]
                            for k, v in headers.items()
                            if k.lower()
                            in {
                                "server",
                                "content-type",
                                "x-powered-by",
                                "strict-transport-security",
                            }
                        },
                        "tls_verified": final_url.startswith("https://"),
                        "hints": hints,
                    },
                )
                text = (html + " " + str(headers)).lower()
                matches = {
                    name: [term for term in terms if term in text] for name, terms in TECH.items()
                }
                tech = signal(
                    "tech_fingerprint",
                    final_url,
                    {
                        "matches": {k: v for k, v in matches.items() if v},
                        "html_snippet": html[:4000],
                    },
                )
                return [meta, tech]
        except Exception as exc:
            return [
                signal("http_metadata", url, error=exc),
                signal("tech_fingerprint", url, error=exc),
            ]

    first, others = await asyncio.gather(browser(), http_and_tech())
    github = await github_signal(first, url, timeout)
    return [first, *others, github]


def github_login(links):
    """Only follow a GitHub profile explicitly linked by the company website."""
    reserved = {
        "about",
        "apps",
        "collections",
        "contact",
        "enterprise",
        "events",
        "explore",
        "features",
        "issues",
        "login",
        "marketplace",
        "orgs",
        "pricing",
        "search",
        "settings",
        "site",
        "sponsors",
        "topics",
    }
    for link in links:
        parts = urlsplit(link)
        if parts.scheme not in {"http", "https"} or parts.hostname not in {
            "github.com",
            "www.github.com",
        }:
            continue
        segments = [segment for segment in parts.path.split("/") if segment]
        if not segments:
            continue
        login = segments[1] if segments[0].lower() == "orgs" and len(segments) > 1 else segments[0]
        if login.lower() not in reserved and re.fullmatch(
            r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", login
        ):
            return login
    return None


async def github_signal(browser_result, url, timeout):
    """Read an independently hosted public profile; never infer identity from the name alone."""
    links = browser_result.get("payload_json", {}).get("github_links", [])
    login = github_login(links)
    if not login:
        return signal("github_profile", url, error="No company-linked GitHub profile found")
    source = f"https://api.github.com/users/{login}"
    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            headers={
                "User-Agent": "CompanyIntelligenceBot/1.0",
                "Accept": "application/vnd.github+json",
            },
            trust_env=False,
        ) as client:
            status, _, content, final_url = await safe_get(client, source)
            if status >= 400:
                raise ValueError(f"GitHub API HTTP {status}")
            data = json.loads(content)
            payload = {
                key: data.get(key)
                for key in (
                    "login",
                    "name",
                    "type",
                    "bio",
                    "blog",
                    "company",
                    "location",
                    "public_repos",
                    "followers",
                    "created_at",
                    "html_url",
                )
            }
            payload["linked_from"] = browser_result.get("source_url", url)
            return signal("github_profile", final_url, payload)
    except Exception as exc:
        return signal("github_profile", source, error=exc)
