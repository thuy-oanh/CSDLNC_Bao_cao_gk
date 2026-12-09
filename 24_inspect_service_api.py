import inspect
import eduhub_core as core

modules = {
    "MONGODB": core.mongo,
    "POSTGRESQL": core.pg,
    "MINIO": core.store,
}

targets = {
    "MONGODB": [
        "search_text", "insert_document", "build_document",
        "get_document", "find_resource"
    ],
    "POSTGRESQL": [
        "insert_resource", "filter_resources",
        "get_resource", "check_duplicate_sha256"
    ],
    "MINIO": [
        "upload_file", "download_file", "get_file",
        "stat_object", "delete_file"
    ],
}

print("=" * 70)
print("KIEM TRA API XAC MINH DU LIEU")
print("=" * 70)

for module_name, module in modules.items():
    print(f"\n========== {module_name} ==========")
    for name in targets[module_name]:
        fn = getattr(module, name, None)
        if callable(fn):
            print(f"\n{name}{inspect.signature(fn)}")
            print(inspect.getdoc(fn) or "(Khong co docstring)")
        else:
            print(f"\n{name}: NOT FOUND")

print("\n========== CORE PRESENCE CHECK ==========")
print(inspect.getsource(core._presence))

print("\nDONE")
