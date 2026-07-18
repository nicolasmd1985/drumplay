import asyncio
from playwright.sync_api import sync_playwright

def sniff_traffic():
    url = "https://www.songsterr.com/a/wsa/korn-blind-drum-tab-s11194"
    print(f"[*] Sniffing API traffic for: {url}")
    
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        
        # Listen to requests
        requests_logged = []
        def on_request(request):
            req_url = request.url
            method = request.method
            if "api" in req_url or "songsterr" in req_url or ".json" in req_url or "revision" in req_url:
                if not any(x in req_url for x in ["googletagmanager", "google-analytics", "facebook", "doubleclick"]):
                    requests_logged.append((method, req_url))
                    
        page.on("request", on_request)
        
        try:
            page.goto(url, timeout=45000)
            page.wait_for_load_state("networkidle")
            
            # Wait another 5 seconds just in case deferred fetches happen
            page.wait_for_timeout(5000)
            
            print(f"[✓] Sniffing completed. Captured {len(requests_logged)} relevant requests:")
            for method, req_url in requests_logged:
                print(f"  {method} {req_url}")
                
        except Exception as e:
            print("[!] Error loading page:", e)
        finally:
            browser.close()

if __name__ == "__main__":
    sniff_traffic()
