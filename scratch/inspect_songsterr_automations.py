import json

with open("scratch/songsterr_drums_full.json") as f:
    data = json.load(f)
    
print("Automations keys:")
automations = data.get("automations", {})
print(list(automations.keys()))

# Look for tempo automations
if "tempo" in automations:
    tempo_auto = automations["tempo"]
    print("\nTempo automations:")
    print(json.dumps(tempo_auto, indent=2))
else:
    # Print all automations
    print("\nAll automations:")
    print(json.dumps(automations, indent=2)[:500])
