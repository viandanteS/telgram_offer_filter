import os
import asyncio
import random
import logging
import re
import gc
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright
from playwright_stealth import stealth_async

logger = logging.getLogger(__name__)

def parse_html(html_content: str, base_url: str = "https://www.zalando.it") -> list[dict]:
    soup = BeautifulSoup(html_content, "html.parser")
    products = []
    
    cards = soup.find_all("article")
    if not cards:
        cards = []
        for a in soup.find_all("a", href=re.compile(r'.*\.html')):
            parent = a.find_parent("div")
            if parent and parent not in cards:
                cards.append(parent)
                
    for card in cards:
        link_tag = card.find("a", href=re.compile(r'.*\.html'))
        if not link_tag:
            continue
        href = link_tag.get("href")
        link = urljoin(base_url, href) if href else None
        if link:
            link = link.split('?')[0]
        if not link:
            continue
            
        brand = None
        title = None
        
        h3_tag = card.find("h3")
        if h3_tag:
            spans = h3_tag.find_all("span")
            if len(spans) >= 2:
                brand = spans[0].get_text(strip=True)
                title = spans[1].get_text(strip=True)
            else:
                title = h3_tag.get_text(separator=" ", strip=True)
        else:
            title = link_tag.get_text(separator=" ", strip=True)
            
        if title:
            title = re.sub(r'\s+', ' ', title).strip()
        if brand:
            brand = re.sub(r'\s+', ' ', brand).strip()
            
        price_texts = []
        for el in card.find_all(string=re.compile(r'€||\d+,\d+')):
            text = el.strip()
            if text:
                price_texts.append(text)
                
        prices = []
        for pt in price_texts:
            match = re.search(r'(\d+[\.,]\d+)', pt)
            if match:
                price_str = match.group(1).replace('.', '').replace(',', '.')
                try:
                    prices.append(float(price_str))
                except ValueError:
                    pass
                    
        unique_prices = []
        for p in prices:
            if p not in unique_prices:
                unique_prices.append(p)
                
        full_price = 0.0
        discounted_price = 0.0
        discount_percentage = 0
        
        if len(unique_prices) >= 2:
            full_price = max(unique_prices)
            discounted_price = min(unique_prices)
            if full_price > 0:
                discount_percentage = round(((full_price - discounted_price) / full_price) * 100)
        elif len(unique_prices) == 1:
            full_price = unique_prices[0]
            discounted_price = unique_prices[0]
            discount_percentage = 0
            
        if discount_percentage < 50:
            continue
            
        products.append({
            "title": title or "Prodotto senza titolo",
            "link": link,
            "brand": brand or "Generico",
            "full_price": full_price,
            "discounted_price": discounted_price,
            "discount_percentage": discount_percentage
        })
        
    return products

async def scrape_zalando_catalog(base_url: str) -> list[dict]:
    logger.info(f"Avvio scraping discreto per URL base: {base_url}")
    all_products = []
    
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=[
                "--disable-dev-shm-usage",
                "--no-sandbox",
                "--disable-gpu",
                "--disable-blink-features=AutomationControlled",
                "--disable-infobars"
            ]
        )
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="it-IT",
            timezone_id="Europe/Rome"
        )
        
        page = await context.new_page()
        await stealth_async(page)
        
        async def block_resources(route):
            if route.request.resource_type in ["image", "font", "media"]:
                await route.abort()
            else:
                await route.continue_()
        await page.route("**/*", block_resources)
        
        try:
            current_page = 1
            previous_page_links = set()
            
            while True:
                if current_page > 1:
                    separator = "&" if "?" in base_url else "?"
                    page_url = f"{base_url}{separator}p={current_page}"
                else:
                    page_url = base_url
                    
                logger.info(f"Scraping pagina {current_page}: {page_url}")
                await page.goto(page_url, wait_until="commit", timeout=45000)
                await asyncio.sleep(random.uniform(4.0, 8.0))
                
                num_scrolls = random.randint(7, 11)
                for _ in range(num_scrolls):
                    scroll_amount = random.randint(550, 950)
                    await page.evaluate(f"window.scrollBy(0, {scroll_amount})")
                    await asyncio.sleep(random.uniform(1.5, 3.5))
                    
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(random.uniform(2.0, 4.0))
                
                html_content = await page.content()
                products = parse_html(html_content)
                
                current_page_links = {p["link"] for p in products if p["link"]}
                if current_page_links and current_page_links.issubset(previous_page_links):
                    logger.info(f"Prodotti duplicati a pagina {current_page}. Fine catalogo.")
                    break
                    
                all_products.extend(products)
                previous_page_links = current_page_links
                
                logger.info(f"Pagina {current_page} completata: estratti {len(products)} prodotti.")
                
                if len(products) < 84:
                    break
                    
                current_page += 1
                
        except Exception as e:
            logger.error(f"Errore durante lo scraping {base_url} (pag {current_page}): {e}")
            
        finally:
            await browser.close()
            gc.collect()
            
    return all_products
