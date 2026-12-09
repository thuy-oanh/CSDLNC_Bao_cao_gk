import inspect
import eduhub_core as core

print("=" * 70)
print("UPLOAD RESOURCE - SOURCE")
print("=" * 70)
print(inspect.getsource(core.upload_resource))

print("\n" + "=" * 70)
print("SEARCH - SOURCE")
print("=" * 70)
print(inspect.getsource(core.search))

print("\n" + "=" * 70)
print("RESULT CLASSES")
print("=" * 70)

for name in ["UploadResult", "SearchResult", "DeleteResult"]:
    cls = getattr(core, name, None)
    print(f"\n{name}:")
    if cls:
        print("Annotations:", getattr(cls, "__annotations__", {}))
        print("Fields:", getattr(cls, "__dataclass_fields__", {}).keys()
              if hasattr(cls, "__dataclass_fields__") else "Not dataclass")
    else:
        print("NOT FOUND")

print("\nDONE")
