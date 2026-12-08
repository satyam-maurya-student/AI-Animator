"""
AI Animator - a small desktop app for building animations frame-by-frame
with AI-generated in-betweens.

Workflow:
  1. Import or start with a first frame (any PNG/JPG).
  2. Type a prompt describing what should happen next
     ("the ball moves 2 inches to the right", "character raises left arm").
  3. Click "Generate Next Frame" - the AI takes the last frame + your
     prompt and produces the next one, which is appended to the timeline.
  4. Repeat to build up the animation.
  5. Play it back, or export as an animated GIF.

Run:
    pip install -r requirements.txt
    python main.py
"""

import json
import os
import threading
import shutil
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

from PIL import Image, ImageTk

import ai_backend

CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".ai_animator_config.json")


def load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f)
    except Exception:
        pass


class AIAnimatorApp(tk.Tk):
    PREVIEW_SIZE = (560, 420)
    THUMB_SIZE = (90, 68)

    def __init__(self):
        super().__init__()
        self.title("AI Animator")
        self.geometry("980x640")
        self.minsize(820, 560)

        self.config_data = load_config()
        self.api_key = self.config_data.get("api_key", "")
        self.fps = tk.IntVar(value=self.config_data.get("fps", 6))

        self.frames = []          # list of dicts: {"path": str, "prompt": str}
        self.thumb_cache = []     # keep PhotoImage refs alive
        self.selected_index = None
        self.playing = False
        self.play_job = None

        self.workdir = os.path.join(os.path.expanduser("~"), "ai_animator_frames")
        os.makedirs(self.workdir, exist_ok=True)

        self._build_menu()
        self._build_layout()

    # ---------------------------------------------------------- UI setup
    def _build_menu(self):
        menubar = tk.Menu(self)

        filemenu = tk.Menu(menubar, tearoff=0)
        filemenu.add_command(label="New Project", command=self.new_project)
        filemenu.add_command(label="Save Project...", command=self.save_project)
        filemenu.add_command(label="Load Project...", command=self.load_project)
        filemenu.add_separator()
        filemenu.add_command(label="Export as GIF...", command=self.export_gif)
        filemenu.add_separator()
        filemenu.add_command(label="Exit", command=self.destroy)
        menubar.add_cascade(label="File", menu=filemenu)

        settingsmenu = tk.Menu(menubar, tearoff=0)
        settingsmenu.add_command(label="Set API Key...", command=self.set_api_key)
        menubar.add_cascade(label="Settings", menu=settingsmenu)

        self.config(menu=menubar)

    def _build_layout(self):
        # Left: frame strip
        left = ttk.Frame(self, width=180)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=6, pady=6)

        ttk.Label(left, text="Timeline", font=("Segoe UI", 11, "bold")).pack(anchor="w")

        strip_container = ttk.Frame(left)
        strip_container.pack(fill=tk.BOTH, expand=True, pady=(4, 4))

        self.strip_canvas = tk.Canvas(strip_container, width=170, highlightthickness=0)
        scrollbar = ttk.Scrollbar(strip_container, orient="vertical", command=self.strip_canvas.yview)
        self.strip_inner = ttk.Frame(self.strip_canvas)
        self.strip_inner.bind(
            "<Configure>",
            lambda e: self.strip_canvas.configure(scrollregion=self.strip_canvas.bbox("all")),
        )
        self.strip_canvas.create_window((0, 0), window=self.strip_inner, anchor="nw")
        self.strip_canvas.configure(yscrollcommand=scrollbar.set)
        self.strip_canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        btns = ttk.Frame(left)
        btns.pack(fill=tk.X, pady=(4, 0))
        ttk.Button(btns, text="Import Frame", command=self.import_frame).pack(fill=tk.X, pady=2)
        ttk.Button(btns, text="Delete Selected", command=self.delete_selected).pack(fill=tk.X, pady=2)

        # Center: preview
        center = ttk.Frame(self)
        center.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=6, pady=6)

        self.preview_label = tk.Label(center, bg="#222", text="No frames yet.\nImport a starting image.",
                                       fg="white", width=60, height=20)
        self.preview_label.pack(fill=tk.BOTH, expand=True)

        playback = ttk.Frame(center)
        playback.pack(fill=tk.X, pady=(6, 0))
        self.play_btn = ttk.Button(playback, text="▶ Play", command=self.toggle_play)
        self.play_btn.pack(side=tk.LEFT)
        ttk.Label(playback, text="FPS:").pack(side=tk.LEFT, padx=(10, 2))
        ttk.Spinbox(playback, from_=1, to=30, width=4, textvariable=self.fps).pack(side=tk.LEFT)

        # Bottom: prompt + generate
        bottom = ttk.Frame(center)
        bottom.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(bottom, text="Describe the next frame:").pack(anchor="w")
        self.prompt_entry = ttk.Entry(bottom)
        self.prompt_entry.pack(fill=tk.X, pady=(2, 6))
        self.prompt_entry.bind("<Return>", lambda e: self.generate_next_frame())

        gen_row = ttk.Frame(bottom)
        gen_row.pack(fill=tk.X)
        self.generate_btn = ttk.Button(gen_row, text="✨ Generate Next Frame", command=self.generate_next_frame)
        self.generate_btn.pack(side=tk.LEFT)
        self.status_label = ttk.Label(gen_row, text="")
        self.status_label.pack(side=tk.LEFT, padx=10)

    # ---------------------------------------------------------- frame mgmt
    def refresh_strip(self):
        for w in self.strip_inner.winfo_children():
            w.destroy()
        self.thumb_cache.clear()

        for i, frame in enumerate(self.frames):
            try:
                img = Image.open(frame["path"]).convert("RGB")
                img.thumbnail(self.THUMB_SIZE)
                photo = ImageTk.PhotoImage(img)
            except Exception:
                continue
            self.thumb_cache.append(photo)

            row = ttk.Frame(self.strip_inner)
            row.pack(fill=tk.X, pady=2)
            style = "TButton"
            lbl = tk.Label(row, image=photo, borderwidth=2,
                            relief="solid" if i == self.selected_index else "flat")
            lbl.pack(side=tk.LEFT)
            lbl.bind("<Button-1>", lambda e, idx=i: self.select_frame(idx))
            ttk.Label(row, text=f"#{i+1}").pack(side=tk.LEFT, padx=4)

        if self.selected_index is None and self.frames:
            self.select_frame(len(self.frames) - 1)
        elif not self.frames:
            self.preview_label.config(image="", text="No frames yet.\nImport a starting image.")

    def select_frame(self, idx):
        self.selected_index = idx
        self.refresh_strip()
        self.show_preview(self.frames[idx]["path"])

    def show_preview(self, path):
        try:
            img = Image.open(path).convert("RGB")
            img.thumbnail(self.PREVIEW_SIZE)
            photo = ImageTk.PhotoImage(img)
            self.preview_label.config(image=photo, text="")
            self.preview_label.image = photo
        except Exception as e:
            self.preview_label.config(image="", text=f"Could not load frame:\n{e}")

    def import_frame(self):
        path = filedialog.askopenfilename(
            title="Choose an image",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp"), ("All files", "*.*")],
        )
        if not path:
            return
        dest = os.path.join(self.workdir, f"frame_{len(self.frames)+1:03d}.png")
        try:
            Image.open(path).convert("RGB").save(dest, "PNG")
        except Exception as e:
            messagebox.showerror("Import failed", str(e))
            return
        self.frames.append({"path": dest, "prompt": "(imported)"})
        self.select_frame(len(self.frames) - 1)

    def delete_selected(self):
        if self.selected_index is None or not self.frames:
            return
        del self.frames[self.selected_index]
        self.selected_index = None
        self.refresh_strip()

    def new_project(self):
        if self.frames and not messagebox.askyesno("New Project", "Discard current frames?"):
            return
        self.frames = []
        self.selected_index = None
        self.refresh_strip()

    # ---------------------------------------------------------- AI generation
    def set_api_key(self):
        key = simpledialog.askstring("OpenAI API Key", "Paste your OpenAI API key:",
                                      show="*", initialvalue=self.api_key)
        if key is not None:
            self.api_key = key.strip()
            self.config_data["api_key"] = self.api_key
            save_config(self.config_data)
            messagebox.showinfo("Saved", "API key saved.")

    def generate_next_frame(self):
        if not self.frames:
            messagebox.showwarning("No frames", "Import a starting frame first.")
            return
        if not self.api_key:
            if not messagebox.askyesno("No API key", "No API key set. Set it now?"):
                return
            self.set_api_key()
            if not self.api_key:
                return

        prompt = self.prompt_entry.get().strip()
        if not prompt:
            messagebox.showwarning("Empty prompt", "Describe what should happen in the next frame.")
            return

        prev_path = self.frames[-1]["path"]
        self.generate_btn.config(state="disabled")
        self.status_label.config(text="Generating...")

        def work():
            try:
                img_bytes = ai_backend.generate_next_frame(prev_path, prompt, self.api_key)
                dest = os.path.join(self.workdir, f"frame_{len(self.frames)+1:03d}.png")
                with open(dest, "wb") as f:
                    f.write(img_bytes)
                self.after(0, lambda: self._on_frame_generated(dest, prompt))
            except ai_backend.AIBackendError as e:
                self.after(0, lambda: self._on_generate_error(str(e)))
            except Exception as e:
                self.after(0, lambda: self._on_generate_error(f"Unexpected error: {e}"))

        threading.Thread(target=work, daemon=True).start()

    def _on_frame_generated(self, dest, prompt):
        self.frames.append({"path": dest, "prompt": prompt})
        self.prompt_entry.delete(0, tk.END)
        self.select_frame(len(self.frames) - 1)
        self.status_label.config(text="Done.")
        self.generate_btn.config(state="normal")

    def _on_generate_error(self, message):
        self.status_label.config(text="Error.")
        self.generate_btn.config(state="normal")
        messagebox.showerror("Generation failed", message)

    # ---------------------------------------------------------- playback
    def toggle_play(self):
        if self.playing:
            self.playing = False
            self.play_btn.config(text="▶ Play")
            if self.play_job:
                self.after_cancel(self.play_job)
        else:
            if not self.frames:
                return
            self.playing = True
            self.play_btn.config(text="⏸ Stop")
            self._play_step(self.selected_index or 0)

    def _play_step(self, idx):
        if not self.playing or not self.frames:
            return
        idx = idx % len(self.frames)
        self.selected_index = idx
        self.show_preview(self.frames[idx]["path"])
        delay_ms = int(1000 / max(1, self.fps.get()))
        self.play_job = self.after(delay_ms, lambda: self._play_step(idx + 1))

    # ---------------------------------------------------------- export / project
    def export_gif(self):
        if len(self.frames) < 2:
            messagebox.showwarning("Not enough frames", "Generate at least 2 frames first.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".gif",
                                             filetypes=[("GIF", "*.gif")])
        if not path:
            return
        try:
            imgs = [Image.open(f["path"]).convert("RGB") for f in self.frames]
            duration_ms = int(1000 / max(1, self.fps.get()))
            imgs[0].save(path, save_all=True, append_images=imgs[1:],
                         duration=duration_ms, loop=0)
            messagebox.showinfo("Exported", f"Saved animation to:\n{path}")
        except Exception as e:
            messagebox.showerror("Export failed", str(e))

    def save_project(self):
        if not self.frames:
            messagebox.showwarning("Nothing to save", "There are no frames yet.")
            return
        folder = filedialog.askdirectory(title="Choose a folder to save the project")
        if not folder:
            return
        try:
            frames_out_dir = os.path.join(folder, "frames")
            os.makedirs(frames_out_dir, exist_ok=True)
            manifest = []
            for i, frame in enumerate(self.frames):
                fname = f"frame_{i+1:03d}.png"
                shutil.copy(frame["path"], os.path.join(frames_out_dir, fname))
                manifest.append({"file": fname, "prompt": frame["prompt"]})
            with open(os.path.join(folder, "project.json"), "w") as f:
                json.dump({"fps": self.fps.get(), "frames": manifest}, f, indent=2)
            messagebox.showinfo("Saved", f"Project saved to:\n{folder}")
        except Exception as e:
            messagebox.showerror("Save failed", str(e))

    def load_project(self):
        folder = filedialog.askdirectory(title="Choose a project folder")
        if not folder:
            return
        manifest_path = os.path.join(folder, "project.json")
        if not os.path.exists(manifest_path):
            messagebox.showerror("Invalid project", "No project.json found in that folder.")
            return
        try:
            with open(manifest_path) as f:
                data = json.load(f)
            self.fps.set(data.get("fps", 6))
            self.frames = []
            for entry in data["frames"]:
                self.frames.append({
                    "path": os.path.join(folder, "frames", entry["file"]),
                    "prompt": entry.get("prompt", ""),
                })
            self.selected_index = None
            self.refresh_strip()
        except Exception as e:
            messagebox.showerror("Load failed", str(e))


if __name__ == "__main__":
    app = AIAnimatorApp()
    app.mainloop()
