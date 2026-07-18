import os
from playwright.sync_api import sync_playwright

def find_hash():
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
            
            # Get the page source HTML
            source = page.content()
            
            # Let's search for the revision ID and hash
            target_hash = "v0-3-2-UhoAXcT1badJKJAL"
            target_rev = "7608154"
            
            print(f"Searching for hash '{target_hash}' in HTML...")
            if target_hash in source:
                print(f"[✓] Hash '{target_hash}' found in page source!")
                # Print around the occurrence
                idx = source.find(target_hash)
                print(f"Context: {source[idx-200:idx+200]}")
            else:
                print(f"[!] Hash '{target_hash}' NOT found in page source.")
                
            print(f"Searching for revision '{target_rev}' in HTML...")
            if target_rev in source:
                print(f"[✓] Revision '{target_rev}' found in page source!")
                idx = source.find(target_rev)
                print(f"Context: {source[idx-200:idx+200]}")
            else:
                print(f"[!] Revision '{target_rev}' NOT found in page source.")
                
            # Let's check window variables again, maybe some variable contains these!
            # E.g. search window attributes recursively
            js_search = """
            () => {
                const results = [];
                function search(obj, path = 'window') {
                    if (!obj || path.length > 100) return;
                    for (let key in obj) {
                        try {
                            const val = obj[key];
                            if (typeof val === 'string' && (val.includes('UhoAX') || val.includes('7608154'))) {
                                results.push(path + '.' + key + ' = ' + val);
                            } else if (typeof val === 'object' && val !== obj) {
                                search(val, path + '.' + key);
                            }
                        } catch (e) {}
                    }
                }
                search(window);
                return results;
            }
            """
            found_vars = page.evaluate(js_search)
            print(f"[✓] JS search found {len(found_vars)} matches in window variables:")
            for fv in found_vars:
                print(f"  {fv}")
                
        except Exception as e:
            print("[!] Error:", e)
        finally:
            browser.close()

if __name__ == "__main__":
    find_hash()
