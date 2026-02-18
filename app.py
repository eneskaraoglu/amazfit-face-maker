import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


WIDGET_RE = re.compile(
    r"(?P<var>\w+)\s*=\s*hmUI\.createWidget\(hmUI\.widget\.(?P<type>\w+),\s*\{\s*(?P<body>.*?)\s*\}\s*\);",
    re.DOTALL,
)

EDITABLE_KEYS = [
    "x",
    "y",
    "w",
    "h",
    "src",
    "center_x",
    "center_y",
    "start_angle",
    "end_angle",
    "hour_path",
    "hour_centerX",
    "hour_centerY",
    "hour_posX",
    "hour_posY",
    "minute_path",
    "minute_centerX",
    "minute_centerY",
    "minute_posX",
    "minute_posY",
    "second_path",
    "second_centerX",
    "second_centerY",
    "second_posX",
    "second_posY",
]

STRING_KEYS = {"src", "hour_path", "minute_path", "second_path"}


def parse_property(body: str, key: str):
    match = re.search(rf"\b{re.escape(key)}:\s*([^,\n]+)", body)
    if not match:
        return None
    value = match.group(1).strip()
    if value.startswith(("'", '"')) and value.endswith(("'", '"')):
        return value[1:-1]
    return value


def replace_property(body: str, key: str, value: str):
    if key in STRING_KEYS:
        raw = f"'{value}'"
    else:
        raw = value
    pattern = re.compile(rf"(\b{re.escape(key)}:\s*)([^,\n]+)")
    if pattern.search(body):
        return pattern.sub(rf"\1{raw}", body, count=1)
    return f"{body}\n              {key}: {raw},"


class WatchFaceEditor(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Amazfit GTR 3 Pro Watch Face Editor")
        self.geometry("1180x760")
        self.minsize(980, 640)

        self.temp_dir = None
        self.project_root = None
        self.app_json_path = None
        self.index_js_path = None
        self.assets_dir = None
        self.app_data = None
        self.index_js = ""
        self.widgets = []
        self.current_widget_index = None
        self.current_photo = None
        self.property_vars = {}

        self._build_ui()

    def _build_ui(self):
        top = ttk.Frame(self, padding=10)
        top.pack(fill=tk.X)

        ttk.Button(top, text="Open Face ZIP", command=self.open_zip).pack(side=tk.LEFT)
        ttk.Button(top, text="Save As ZIP", command=self.save_zip_as).pack(side=tk.LEFT, padx=8)
        ttk.Button(top, text="Reload", command=self.reload_from_disk).pack(side=tk.LEFT)

        self.status_var = tk.StringVar(value="Open a watch face .zip file to start.")
        ttk.Label(top, textvariable=self.status_var).pack(side=tk.LEFT, padx=14)

        meta = ttk.LabelFrame(self, text="App Metadata (app.json)", padding=10)
        meta.pack(fill=tk.X, padx=10)

        self.meta_vars = {
            "appName": tk.StringVar(),
            "vendor": tk.StringVar(),
            "version_name": tk.StringVar(),
            "version_code": tk.StringVar(),
            "icon": tk.StringVar(),
        }

        ttk.Label(meta, text="Name").grid(row=0, column=0, sticky=tk.W)
        ttk.Entry(meta, textvariable=self.meta_vars["appName"], width=28).grid(row=0, column=1, padx=4)
        ttk.Label(meta, text="Vendor").grid(row=0, column=2, sticky=tk.W, padx=(12, 0))
        ttk.Entry(meta, textvariable=self.meta_vars["vendor"], width=18).grid(row=0, column=3, padx=4)
        ttk.Label(meta, text="Version Name").grid(row=0, column=4, sticky=tk.W, padx=(12, 0))
        ttk.Entry(meta, textvariable=self.meta_vars["version_name"], width=14).grid(row=0, column=5, padx=4)
        ttk.Label(meta, text="Version Code").grid(row=0, column=6, sticky=tk.W, padx=(12, 0))
        ttk.Entry(meta, textvariable=self.meta_vars["version_code"], width=8).grid(row=0, column=7, padx=4)
        ttk.Label(meta, text="Icon").grid(row=0, column=8, sticky=tk.W, padx=(12, 0))
        ttk.Entry(meta, textvariable=self.meta_vars["icon"], width=14).grid(row=0, column=9, padx=4)
        ttk.Button(meta, text="Apply Metadata", command=self.apply_metadata).grid(row=0, column=10, padx=(12, 0))

        body = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        body.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        left = ttk.Frame(body, padding=8)
        body.add(left, weight=1)
        ttk.Label(left, text="Widgets in watchface/index.js").pack(anchor=tk.W)
        self.widget_list = tk.Listbox(left, exportselection=False)
        self.widget_list.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
        self.widget_list.bind("<<ListboxSelect>>", self.on_widget_select)

        right = ttk.Frame(body, padding=8)
        body.add(right, weight=2)

        self.editor_frame = ttk.LabelFrame(right, text="Selected Widget Properties", padding=10)
        self.editor_frame.pack(fill=tk.BOTH, expand=True)

        preview = ttk.LabelFrame(right, text="Preview Asset", padding=10)
        preview.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        self.preview_label = ttk.Label(preview, text="No image selected", anchor=tk.CENTER)
        self.preview_label.pack(fill=tk.BOTH, expand=True)

    def set_status(self, text: str):
        self.status_var.set(text)

    def clear_editor(self):
        for child in self.editor_frame.winfo_children():
            child.destroy()
        self.property_vars = {}
        self.current_widget_index = None

    def open_zip(self):
        zip_path = filedialog.askopenfilename(
            title="Select Watch Face ZIP",
            filetypes=[("ZIP files", "*.zip"), ("All files", "*.*")],
        )
        if not zip_path:
            return
        self.load_zip(zip_path)

    def cleanup_temp(self):
        if self.temp_dir and Path(self.temp_dir).exists():
            shutil.rmtree(self.temp_dir, ignore_errors=True)
        self.temp_dir = None

    def load_zip(self, zip_path: str):
        self.cleanup_temp()
        self.temp_dir = tempfile.mkdtemp(prefix="amazfit-face-")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(self.temp_dir)

        self.project_root = Path(self.temp_dir)
        self.app_json_path = self.project_root / "app.json"
        self.index_js_path = self.project_root / "watchface" / "index.js"
        self.assets_dir = self.project_root / "assets"

        if not self.app_json_path.exists() or not self.index_js_path.exists():
            messagebox.showerror("Invalid face package", "Missing app.json or watchface/index.js in zip.")
            self.set_status("Failed to open package.")
            return

        self.reload_from_disk()
        self.set_status(f"Loaded: {Path(zip_path).name}")

    def reload_from_disk(self):
        if not self.app_json_path or not self.app_json_path.exists():
            return

        self.app_data = json.loads(self.app_json_path.read_text(encoding="utf-8"))
        self.index_js = self.index_js_path.read_text(encoding="utf-8")
        self.widgets = []

        for match in WIDGET_RE.finditer(self.index_js):
            body = match.group("body")
            props = {}
            for key in EDITABLE_KEYS:
                value = parse_property(body, key)
                if value is not None:
                    props[key] = value
            self.widgets.append(
                {
                    "var": match.group("var"),
                    "type": match.group("type"),
                    "body_start": match.start("body"),
                    "body_end": match.end("body"),
                    "body": body,
                    "props": props,
                }
            )

        self.meta_vars["appName"].set(self.app_data.get("app", {}).get("appName", ""))
        self.meta_vars["vendor"].set(self.app_data.get("app", {}).get("vender", ""))
        version = self.app_data.get("app", {}).get("version", {})
        self.meta_vars["version_name"].set(str(version.get("name", "")))
        self.meta_vars["version_code"].set(str(version.get("code", "")))
        self.meta_vars["icon"].set(self.app_data.get("app", {}).get("icon", ""))

        self.widget_list.delete(0, tk.END)
        for idx, w in enumerate(self.widgets):
            self.widget_list.insert(tk.END, f"{idx + 1}. {w['var']} ({w['type']})")

        self.clear_editor()
        self.preview_label.configure(image="", text="No image selected")

    def apply_metadata(self):
        if not self.app_data:
            return
        app = self.app_data.setdefault("app", {})
        version = app.setdefault("version", {})
        app["appName"] = self.meta_vars["appName"].get().strip()
        app["vender"] = self.meta_vars["vendor"].get().strip()
        version["name"] = self.meta_vars["version_name"].get().strip()
        try:
            version["code"] = int(self.meta_vars["version_code"].get().strip())
        except ValueError:
            messagebox.showerror("Invalid value", "Version code must be a number.")
            return
        app["icon"] = self.meta_vars["icon"].get().strip()
        messagebox.showinfo("Metadata", "Metadata staged. Click Save As ZIP to export.")

    def on_widget_select(self, _event=None):
        selection = self.widget_list.curselection()
        if not selection:
            return
        idx = selection[0]
        self.current_widget_index = idx
        widget = self.widgets[idx]

        self.clear_editor()
        ttk.Label(
            self.editor_frame,
            text=f"{widget['var']} ({widget['type']})",
            font=("Segoe UI", 10, "bold"),
        ).grid(row=0, column=0, sticky=tk.W, pady=(0, 8))

        row = 1
        for key in sorted(widget["props"].keys()):
            var = tk.StringVar(value=str(widget["props"][key]))
            self.property_vars[key] = var
            ttk.Label(self.editor_frame, text=key).grid(row=row, column=0, sticky=tk.W, pady=2)
            ttk.Entry(self.editor_frame, textvariable=var, width=26).grid(row=row, column=1, sticky=tk.W, padx=6, pady=2)
            row += 1

        ttk.Button(self.editor_frame, text="Apply Widget Changes", command=self.apply_widget_changes).grid(
            row=row, column=0, columnspan=2, sticky=tk.W, pady=(8, 0)
        )

        self.update_preview(widget["props"])

    def update_preview(self, props):
        image_file = None
        for key in ["src", "hour_path", "minute_path", "second_path"]:
            if props.get(key):
                image_file = props[key]
                break

        if not image_file or not self.assets_dir:
            self.preview_label.configure(image="", text="No image selected")
            self.current_photo = None
            return

        img_path = self.assets_dir / image_file
        if not img_path.exists():
            self.preview_label.configure(image="", text=f"Missing asset: {image_file}")
            self.current_photo = None
            return

        try:
            self.current_photo = tk.PhotoImage(file=str(img_path))
            self.preview_label.configure(image=self.current_photo, text="")
        except tk.TclError:
            self.preview_label.configure(image="", text=f"Cannot render: {image_file}")
            self.current_photo = None

    def apply_widget_changes(self):
        if self.current_widget_index is None:
            return
        widget = self.widgets[self.current_widget_index]
        body = widget["body"]

        for key, var in self.property_vars.items():
            new_value = var.get().strip()
            if not new_value:
                continue
            body = replace_property(body, key, new_value)
            widget["props"][key] = new_value

        widget["body"] = body
        self.update_preview(widget["props"])
        messagebox.showinfo("Widget", "Widget changes staged. Click Save As ZIP to export.")

    def build_index_js(self):
        if not self.widgets:
            return self.index_js

        updated = self.index_js
        for widget in reversed(self.widgets):
            start = widget["body_start"]
            end = widget["body_end"]
            updated = updated[:start] + widget["body"] + updated[end:]
        return updated

    def save_zip_as(self):
        if not self.project_root:
            messagebox.showerror("No project", "Open a watch face zip first.")
            return

        output_path = filedialog.asksaveasfilename(
            title="Save Edited Watch Face As ZIP",
            defaultextension=".zip",
            filetypes=[("ZIP files", "*.zip"), ("All files", "*.*")],
        )
        if not output_path:
            return

        self.app_json_path.write_text(json.dumps(self.app_data, indent=2, ensure_ascii=False), encoding="utf-8")
        self.index_js_path.write_text(self.build_index_js(), encoding="utf-8")

        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in self.project_root.rglob("*"):
                if p.is_file():
                    zf.write(p, arcname=str(p.relative_to(self.project_root)))

        self.set_status(f"Saved: {Path(output_path).name}")
        messagebox.showinfo("Saved", f"Exported edited watch face:\n{output_path}")

    def destroy(self):
        self.cleanup_temp()
        super().destroy()


if __name__ == "__main__":
    app = WatchFaceEditor()
    app.mainloop()
