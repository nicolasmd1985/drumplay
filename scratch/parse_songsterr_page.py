import json
import re
from playwright.sync_api import sync_playwright

def parse_page():
    url = "https://www.songsterr.com/a/wsa/korn-blind-drum-tab-s11194"
    print(f"[*] Navigating to Songsterr: {url}")
    
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        
        try:
            page.goto(url, timeout=40000)
            page.wait_for_load_state("networkidle")
            
            # Find all script tags
            scripts = page.query_selector_all("script")
            print(f"[*] Found {len(scripts)} script tags.")
            
            app_data = None
            for idx, s in enumerate(scripts):
                t = s.get_attribute("type") or ""
                inner = s.inner_html() or ""
                if t == "application/json" and "revisionId" in inner:
                    print(f"[✓] Script {idx} matches application/json and contains 'revisionId'. Length: {len(inner)}")
                    try:
                        app_data = json.loads(inner)
                        break
                    except Exception as e:
                        print("Error parsing JSON in script tag:", e)
                        
            if not app_data:
                # Let's search inside window object fields directly without deep recursion
                # E.g. get window.INITIAL_STATE or next state
                print("[*] Trying to evaluate window variables directly...")
                for expr in ["window.__NEXT_DATA__", "window.__APP_DATA__", "window.INITIAL_STATE", "window.state"]:
                    try:
                        res = page.evaluate(f"() => {expr}")
                        if res and "revisionId" in str(res):
                            print(f"[✓] Found matching data in expression: {expr}")
                            app_data = res
                            break
                    except:
                        pass
                        
            if app_data:
                # Dump structure for debugging
                with open("scratch/songsterr_app_data_raw.json", "w") as f:
                    json.dump(app_data, f, indent=2, default=str)
                print("[✓] Dumped app_data to scratch/songsterr_app_data_raw.json")
                
                # Let's write a helper to recursively search for songId, revisionId, image, tracks
                def search_keys(obj, path=""):
                    results = {}
                    if isinstance(obj, dict):
                        for k, v in obj.items():
                            current_path = f"{path}.{k}" if path else k
                            if k in ["songId", "revisionId", "image", "tracks"]:
                                results[k] = (v, current_path)
                            if isinstance(v, (dict, list)):
                                results.update(search_keys(v, current_path))
                    elif isinstance(obj, list):
                        for idx, item in enumerate(obj):
                            results.update(search_keys(item, f"{path}[{idx}]"))
                    return results
                    
                found = search_keys(app_data)
                print("\n=== SEARCH RESULTS IN JSON ===")
                for k, (v, path) in found.items():
                    if k == "tracks":
                        print(f"  {k} at path: '{path}' (length: {len(v)})")
                        for idx, t in enumerate(v):
                            print(f"    Track {idx}: name='{t.get('name')}', instrument='{t.get('instrument')}', tuning='{t.get('tuning')}'")
                    else:
                        print(f"  {k}: {v} at path: '{path}'")
                        
            else:
                print("[!] Could not locate app_data in page.")
                
        except Exception as e:
            print("[!] Error:", e)
        finally:
            browser.close()

if __name__ == "__main__":
    parse_page()
