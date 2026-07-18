import json

with open("scratch/songsterr_app_data_raw.json") as f:
    app_data = json.load(f)
    
song_id = app_data.get("stack", {}).get("songId")
revision_id = app_data.get("stack", {}).get("revisionId")
meta_current = app_data.get("meta", {}).get("current", {})
image_hash = meta_current.get("image")
tracks = meta_current.get("tracks", [])

print("Direct Traversal:")
print(f"  song_id: {song_id}")
print(f"  revision_id: {revision_id}")
print(f"  image_hash: {image_hash}")
print(f"  tracks count: {len(tracks)}")
