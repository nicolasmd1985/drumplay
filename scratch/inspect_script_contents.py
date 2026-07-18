import json
from playwright.sync_api import sync_playwright

def inspect_scripts():
    url = "https://www.songsterr.com/a/wsa/song-s11194"
    print(f"[*] Navigating to: {url}")
    
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        
        try:
            page.goto(url, timeout=40000)
            page.wait_for_load_state("networkidle")
            
            scripts = page.query_selector_all("script")
            print(f"[✓] Found {len(scripts)} scripts.")
            
            for idx, s in enumerate(scripts):
                t = s.get_attribute("type") or ""
                inner = s.inner_html() or ""
                print(f"Script {idx}: type='{t}', length={len(inner)}")
                if len(inner) > 100:
                    print(f"  Starts with: {inner[:150]}")
                    print(f"  Contains 'revisionId': {'revisionId' in inner}")
                    print(f"  Contains 'image': {'image' in inner}")
                    print(f"  Contains 'tracks': {'tracks' in inner}")
                    
        except Exception as e:
            print("[!] Error:", e)
        finally:
            browser.close()

if __name__ == "__main__":
    inspect_scripts()
