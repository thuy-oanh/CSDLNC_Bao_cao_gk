import inspect
import eduhub_core as core

print("=" * 60)
print("KIEM TRA API TICH HOP EDUHUB")
print("=" * 60)

for name in ["upload_resource", "search", "delete_resource"]:
    fn = getattr(core, name, None)
    print(f"\n{name}:")
    if fn:
        print("Signature:", inspect.signature(fn))
        print(inspect.getdoc(fn) or "(Khong co docstring)")
    else:
        print("NOT FOUND")

print("\nDONE")
