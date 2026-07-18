import json
import os
from playwright.sync_api import sync_playwright

def inspect_redux():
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
            
            json_str = page.evaluate("() => { \
                const scripts = Array.from(document.querySelectorAll('script[type=\"application/json\"]')); \
                for (let s of scripts) { \
                    if (s.innerHTML.includes('revision') || s.innerHTML.includes('song')) { \
                        return s.innerHTML; \
                    } \
                } \
                return null; \
            }")
            
            if json_str:
                data = json.loads(json_str)
                print("[✓] Loaded Redux/Next JSON data.")
                
                # Check routeContent
                rc = data.get("routeContent", {})
                print(f"routeContent keys: {list(rc.keys())}")
                
                # Let's inspect sub-keys
                for key in ["song", "revision", "activeRevision", "tab", "meta", "track"]:
                    if key in rc:
                        print(f"  Found key '{key}' in routeContent!")
                        
                # Let's print info about "song" and "revision"
                song_data = rc.get("song", {})
                print(f"  Song Title: {song_data.get('title')}, Artist: {song_data.get('artist')}")
                
                revision_data = rc.get("revision", {})
                print(f"  Revision ID: {revision_data.get('id')}")
                print(f"  Revision keys: {list(revision_data.keys())}")
                
                # Check tracks
                if "tracks" in revision_data:
                    tracks = revision_data["tracks"]
                    for idx, t in enumerate(tracks):
                        print(f"    Track {idx}: name='{t.get('name')}', instrument='{t.get('instrument')}'")
                        print(f"      tuning: {t.get('tuning')}, volume: {t.get('volume')}")
                        print(f"      keys: {list(t.keys())}")
                        
                        # Is there a GP/source URL? E.g., 'sourceUrl' or 'attachmentUrl' or similar?
                        # Let's search track properties for URLs or attachment IDs!
                        for k, v in t.items():
                            if isinstance(v, str) and ("http" in v or "api" in v or ".gp" in v or "/" in v):
                                print(f"        Track Key '{k}' contains URL/path: '{v}'")
                                
                # Is there a root-level revision property? E.g. sourceUrl, attachmentUrl, guitarProUrl?
                for k, v in revision_data.items():
                    if isinstance(v, str) and ("http" in v or "api" in v or ".gp" in v or "/" in v):
                        print(f"    Revision Key '{k}' contains URL/path: '{v}'")
                        
                # Let's save routeContent to study it
                with open("scratch/songsterr_route_content.json", "w") as f:
                    json.dump(rc, f, indent=2)
                print("[✓] Saved routeContent to scratch/songsterr_route_content.json")
                
            else:
                print("[!] No matching JSON script tag found.")
        except Exception as e:
            print("[!] Error:", e)
        finally:
            browser.close()

if __name__ == "__main__":
    inspect_redux()
