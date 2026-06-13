import os
import re
import json
import time
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
import pypdf
import pyttsx3

# Set CustomTkinter theme and colors
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

HISTORY_FILE = "audiobook_history.json"

# --- Speech Worker Thread ---
class SpeechWorker(threading.Thread):
    def __init__(self, app, sentences, start_idx, voice_id, speed_rate):
        super().__init__()
        self.app = app
        self.sentences = sentences
        self.current_idx = start_idx
        self.voice_id = voice_id
        self.speed_rate = speed_rate
        self.daemon = True
        self._paused = False
        self._stopped = False
        self.lock = threading.Lock()
        self.engine = None

    def run(self):
        engine = self.app.engine
        if not engine:
            self.app.after(0, self.app.on_speech_error, "TTS Engine not initialized.")
            return

        while self.current_idx < len(self.sentences) and not self._stopped:
            # Check pause state
            with self.lock:
                if self._paused:
                    time.sleep(0.1)
                    continue

            sentence = self.sentences[self.current_idx]
            
            # Notify UI of the sentence start (must be thread-safe)
            self.app.after(0, self.app.on_sentence_start, self.current_idx)

            # Update settings on the engine before speaking
            try:
                if self.voice_id:
                    engine.setProperty('voice', self.voice_id)
                engine.setProperty('rate', self.speed_rate)

                # Speak the sentence
                engine.say(sentence)
                engine.runAndWait()
            except Exception as e:
                print(f"TTS Engine runtime error: {e}")
                if "run loop already started" in str(e):
                    try:
                        engine.endLoop()
                    except:
                        pass
                break

            self.current_idx += 1

        # Callback on completion if not stopped
        if not self._stopped:
            self.app.after(0, self.app.on_speech_finished)

    def pause_reading(self):
        with self.lock:
            self._paused = True

    def resume_reading(self):
        with self.lock:
            self._paused = False

    def stop_reading(self):
        with self.lock:
            self._stopped = True
        try:
            if self.app.engine:
                self.app.engine.stop()
        except Exception as e:
            print(f"Error calling engine.stop(): {e}")

# --- Main App Class ---
class AudioBookApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        # Window Configuration
        self.title("AudioBook Reader Pro")
        self.geometry("1100x750")
        self.minsize(900, 650)

        # Retrieve System Voices and Initialize Engine
        try:
            self.engine = pyttsx3.init()
            voices = self.engine.getProperty('voices')
            self.voice_dict = {f"{v.name} ({'Male' if 'male' in v.name.lower() else 'Female'})": v.id for v in voices}
        except Exception as e:
            print(f"Failed to initialize TTS engine: {e}")
            self.voice_dict = {"Default Voice": None}
            self.engine = None

        # App State variables
        self.file_path = None
        self.pdf_reader = None
        self.total_pages = 0
        self.current_page_idx = 0
        self.sentences = []
        self.sentence_indices = []
        self.current_sentence_idx = 0
        self.speech_thread = None
        self.is_reading = False
        self.is_paused = False
        self.recent_books_map = {}

        # Configure Grid Layout
        self.grid_columnconfigure(0, weight=0, minsize=260)  # Sidebar
        self.grid_columnconfigure(1, weight=1)               # Main Panel
        self.grid_rowconfigure(0, weight=1)

        # Build UI Components
        self.create_sidebar()
        self.create_main_panel()

        # Load Recent Books list
        self.update_recent_books_dropdown()

        # Update highlighted style based on theme
        self.update_highlight_style()

    # --- UI Creation Methods ---
    def create_sidebar(self):
        # Sidebar Frame
        self.sidebar = ctk.CTkFrame(self, corner_radius=0)
        self.sidebar.grid(row=0, column=0, sticky="nsew", padx=0, pady=0)
        self.sidebar.grid_columnconfigure(0, weight=1)

        # App Logo / Title
        self.lbl_logo = ctk.CTkLabel(
            self.sidebar, 
            text="🎧 AudioBook Pro", 
            font=ctk.CTkFont(family="Segoe UI", size=22, weight="bold"),
            text_color="#1f538d"
        )
        self.lbl_logo.grid(row=0, column=0, padx=20, pady=(25, 5), sticky="w")

        self.lbl_subtitle = ctk.CTkLabel(
            self.sidebar, 
            text="Advanced PDF Reader", 
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="gray"
        )
        self.lbl_subtitle.grid(row=1, column=0, padx=20, pady=(0, 20), sticky="w")

        # Divider
        self.divider = ctk.CTkFrame(self.sidebar, height=2, fg_color="gray30")
        self.divider.grid(row=2, column=0, sticky="ew", padx=15, pady=0)

        # Recent Books Section
        self.lbl_recent = ctk.CTkLabel(
            self.sidebar, 
            text="Recent Books", 
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold")
        )
        self.lbl_recent.grid(row=3, column=0, padx=20, pady=(20, 5), sticky="w")

        self.recent_books_combo = ctk.CTkComboBox(
            self.sidebar, 
            command=self.on_recent_book_selected,
            values=["No recent books"]
        )
        self.recent_books_combo.grid(row=4, column=0, padx=20, pady=(0, 20), sticky="ew")

        # Settings Section Container
        self.settings_frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        self.settings_frame.grid(row=5, column=0, sticky="ew", padx=20, pady=0)
        self.settings_frame.grid_columnconfigure(0, weight=1)

        # Voice Configuration
        self.lbl_voice = ctk.CTkLabel(
            self.settings_frame, 
            text="Voice Engine", 
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold")
        )
        self.lbl_voice.grid(row=0, column=0, pady=(0, 5), sticky="w")

        self.voice_var = ctk.StringVar(value=list(self.voice_dict.keys())[0] if self.voice_dict else "")
        self.voice_combo = ctk.CTkComboBox(
            self.settings_frame, 
            variable=self.voice_var, 
            values=list(self.voice_dict.keys())
        )
        self.voice_combo.grid(row=1, column=0, pady=(0, 15), sticky="ew")

        # Speech Rate Configuration
        self.lbl_speed_title = ctk.CTkLabel(
            self.settings_frame, 
            text="Speed: 150 WPM", 
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold")
        )
        self.lbl_speed_title.grid(row=2, column=0, pady=(0, 5), sticky="w")

        self.rate_scale = ctk.CTkSlider(
            self.settings_frame, 
            from_=100, 
            to=300, 
            number_of_steps=40,
            command=self.on_speed_changed
        )
        self.rate_scale.set(150)
        self.rate_scale.grid(row=3, column=0, pady=(0, 15), sticky="ew")

        # Text Customization
        self.lbl_font_title = ctk.CTkLabel(
            self.settings_frame, 
            text="Text View Settings", 
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold")
        )
        self.lbl_font_title.grid(row=4, column=0, pady=(0, 5), sticky="w")

        self.font_family_var = ctk.StringVar(value="Segoe UI")
        self.font_family_combo = ctk.CTkComboBox(
            self.settings_frame, 
            variable=self.font_family_var,
            values=["Segoe UI", "Arial", "Courier New", "Times New Roman", "Consolas"],
            command=self.apply_text_settings
        )
        self.font_family_combo.grid(row=5, column=0, pady=(0, 8), sticky="ew")

        self.font_size_var = ctk.StringVar(value="14")
        self.font_size_combo = ctk.CTkComboBox(
            self.settings_frame, 
            variable=self.font_size_var,
            values=[str(i) for i in range(10, 32, 2)],
            command=self.apply_text_settings
        )
        self.font_size_combo.grid(row=6, column=0, pady=(0, 15), sticky="ew")

        # Theme Selector
        self.lbl_theme = ctk.CTkLabel(
            self.settings_frame, 
            text="Theme Mode", 
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold")
        )
        self.lbl_theme.grid(row=7, column=0, pady=(0, 5), sticky="w")

        self.theme_menu = ctk.CTkOptionMenu(
            self.settings_frame,
            values=["Dark", "Light", "System"],
            command=self.change_appearance_mode
        )
        self.theme_menu.set("Dark")
        self.theme_menu.grid(row=8, column=0, pady=(0, 15), sticky="ew")

        # Footer Version Label
        self.lbl_version = ctk.CTkLabel(
            self.sidebar, 
            text="v2.0 • Premium Upgrade", 
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color="gray50"
        )
        self.lbl_version.grid(row=6, column=0, pady=(15, 15), sticky="s")
        self.sidebar.rowconfigure(6, weight=1) # Pushes version to bottom

    def create_main_panel(self):
        # Main container
        self.main_panel = ctk.CTkFrame(self, fg_color="transparent")
        self.main_panel.grid(row=0, column=1, sticky="nsew", padx=20, pady=20)
        self.main_panel.grid_columnconfigure(0, weight=1)
        self.main_panel.grid_rowconfigure(2, weight=1) # Text area row

        # Row 0: Toolbar Frame
        self.toolbar = ctk.CTkFrame(self.main_panel, fg_color="transparent")
        self.toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.toolbar.grid_columnconfigure(3, weight=1) # Spacer between buttons and search

        self.btn_browse = ctk.CTkButton(
            self.toolbar, 
            text="📂 Open PDF", 
            width=120, 
            command=self.browse_pdf
        )
        self.btn_browse.grid(row=0, column=0, padx=(0, 10))

        self.btn_save_audio = ctk.CTkButton(
            self.toolbar, 
            text="💾 Save Audio", 
            width=120, 
            command=self.save_audio
        )
        self.btn_save_audio.grid(row=0, column=1, padx=10)

        self.btn_export_text = ctk.CTkButton(
            self.toolbar, 
            text="📄 Export Text", 
            width=120, 
            command=self.export_text
        )
        self.btn_export_text.grid(row=0, column=2, padx=10)

        # Search box container (aligned right)
        self.search_frame = ctk.CTkFrame(self.toolbar, fg_color="transparent")
        self.search_frame.grid(row=0, column=4, sticky="e")

        self.search_entry = ctk.CTkEntry(
            self.search_frame, 
            placeholder_text="Search page...",
            width=180
        )
        self.search_entry.grid(row=0, column=0, padx=(0, 5))
        self.search_entry.bind("<Return>", lambda e: self.search_text())

        self.btn_search = ctk.CTkButton(
            self.search_frame, 
            text="🔍", 
            width=35, 
            command=self.search_text
        )
        self.btn_search.grid(row=0, column=1, padx=2)

        self.btn_search_clear = ctk.CTkButton(
            self.search_frame, 
            text="✖", 
            width=35, 
            fg_color="gray30", 
            hover_color="gray40",
            command=self.clear_search
        )
        self.btn_search_clear.grid(row=0, column=2, padx=2)

        # Row 1: File Information Bar
        self.info_bar = ctk.CTkFrame(self.main_panel, height=40, fg_color="gray15" if ctk.get_appearance_mode() == "Dark" else "gray85")
        self.info_bar.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.info_bar.grid_columnconfigure(0, weight=1)

        self.lbl_file_info = ctk.CTkLabel(
            self.info_bar, 
            text="No PDF loaded. Click 'Open PDF' to begin.",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color="gray"
        )
        self.lbl_file_info.grid(row=0, column=0, padx=15, pady=5, sticky="w")

        # Row 2: Text Display Box
        self.text_textbox = ctk.CTkTextbox(
            self.main_panel, 
            font=(self.font_family_var.get(), int(self.font_size_var.get())),
            wrap="word",
            corner_radius=8,
            border_width=1,
            border_color="gray30"
        )
        self.text_textbox.grid(row=2, column=0, sticky="nsew", pady=0)

        # Row 3: Bottom Control Panel
        self.control_panel = ctk.CTkFrame(self.main_panel, fg_color="transparent")
        self.control_panel.grid(row=3, column=0, sticky="ew", pady=(15, 0))
        self.control_panel.grid_columnconfigure(0, weight=1)

        # Progress bar
        self.progress_bar = ctk.CTkProgressBar(self.control_panel)
        self.progress_bar.set(0)
        self.progress_bar.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 15))

        # Horizontal alignment for navigation, playback and state indicators
        self.playback_container = ctk.CTkFrame(self.control_panel, fg_color="transparent")
        self.playback_container.grid(row=1, column=0, sticky="ew")
        self.playback_container.grid_columnconfigure(0, weight=1)
        self.playback_container.grid_columnconfigure(1, weight=1)
        self.playback_container.grid_columnconfigure(2, weight=1)

        # Sub-container 1: Page Navigation
        self.nav_frame = ctk.CTkFrame(self.playback_container, fg_color="transparent")
        self.nav_frame.grid(row=0, column=0, sticky="w")

        self.btn_prev = ctk.CTkButton(
            self.nav_frame, 
            text="◀", 
            width=35, 
            state="disabled",
            command=self.prev_page
        )
        self.btn_prev.grid(row=0, column=0, padx=2)

        self.page_entry_var = ctk.StringVar(value="0")
        self.page_entry = ctk.CTkEntry(
            self.nav_frame, 
            textvariable=self.page_entry_var, 
            width=45, 
            justify="center",
            state="disabled"
        )
        self.page_entry.grid(row=0, column=1, padx=5)
        self.page_entry.bind("<Return>", lambda e: self.on_page_entry_submit())

        self.lbl_page_total = ctk.CTkLabel(
            self.nav_frame, 
            text="of 0", 
            font=ctk.CTkFont(family="Segoe UI", size=13)
        )
        self.lbl_page_total.grid(row=0, column=2, padx=(2, 10))

        self.btn_next = ctk.CTkButton(
            self.nav_frame, 
            text="▶", 
            width=35, 
            state="disabled",
            command=self.next_page
        )
        self.btn_next.grid(row=0, column=3, padx=2)

        # Sub-container 2: Media Playback controls (centered)
        self.media_frame = ctk.CTkFrame(self.playback_container, fg_color="transparent")
        self.media_frame.grid(row=0, column=1, sticky="")

        self.btn_rewind = ctk.CTkButton(
            self.media_frame, 
            text="⏮ Sentence", 
            width=90, 
            command=self.prev_sentence
        )
        self.btn_rewind.grid(row=0, column=0, padx=5)

        self.btn_play = ctk.CTkButton(
            self.media_frame, 
            text="▶ Play", 
            width=110, 
            fg_color="#2ecc71", 
            hover_color="#27ae60",
            text_color="white",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            state="disabled",
            command=self.play_speech
        )
        self.btn_play.grid(row=0, column=1, padx=5)

        self.btn_stop = ctk.CTkButton(
            self.media_frame, 
            text="⏹ Stop", 
            width=90, 
            fg_color="#e74c3c", 
            hover_color="#c0392b",
            text_color="white",
            state="disabled",
            command=self.stop_speech
        )
        self.btn_stop.grid(row=0, column=2, padx=5)

        self.btn_forward = ctk.CTkButton(
            self.media_frame, 
            text="Sentence ⏭", 
            width=90, 
            command=self.next_sentence
        )
        self.btn_forward.grid(row=0, column=3, padx=5)

        # Sub-container 3: Empty right element for layout symmetry
        self.dummy_frame = ctk.CTkFrame(self.playback_container, fg_color="transparent", width=150)
        self.dummy_frame.grid(row=0, column=2, sticky="e")

        # Status Bar
        self.lbl_status = ctk.CTkLabel(
            self.main_panel, 
            text="Ready", 
            anchor="w",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="gray"
        )
        self.lbl_status.grid(row=4, column=0, sticky="ew", pady=(10, 0))

    # --- Core Logic Methods ---
    def set_status(self, text):
        self.lbl_status.configure(text=text)

    def update_progress_bar(self):
        if not self.sentences:
            self.progress_bar.set(0)
            return
        progress = self.current_sentence_idx / len(self.sentences)
        self.progress_bar.set(progress)

    def on_speed_changed(self, value):
        wpm = int(value)
        self.lbl_speed_title.configure(text=f"Speed: {wpm} WPM")
        if self.speech_thread:
            self.speech_thread.speed_rate = wpm

    def apply_text_settings(self, *args):
        font_family = self.font_family_var.get()
        try:
            font_size = int(self.font_size_var.get())
        except ValueError:
            font_size = 14
        self.text_textbox.configure(font=(font_family, font_size))

    def change_appearance_mode(self, new_mode):
        ctk.set_appearance_mode(new_mode)
        # Update colors on widgets that don't auto-update tags
        bg_color = "gray15" if new_mode == "Dark" else "gray85"
        self.info_bar.configure(fg_color=bg_color)
        self.after(200, self.update_highlight_style)

    def update_highlight_style(self):
        mode = ctk.get_appearance_mode()
        if mode == "Dark":
            self.text_textbox.tag_config("highlight", background="#1f538d", foreground="white")
        else:
            self.text_textbox.tag_config("highlight", background="#adc8e6", foreground="black")

    def browse_pdf(self):
        file_path = filedialog.askopenfilename(filetypes=[("PDF Files", "*.pdf")])
        if file_path:
            self.open_pdf_file(file_path)

    def open_pdf_file(self, file_path, target_page=0, target_sentence=0):
        self.stop_speech()
        try:
            self.file_path = file_path
            self.lbl_file_info.configure(
                text=os.path.basename(file_path),
                text_color="white" if ctk.get_appearance_mode() == "Dark" else "black"
            )

            # Load PDF
            self.pdf_reader = pypdf.PdfReader(file_path)
            self.total_pages = len(self.pdf_reader.pages)

            # Enable UI components
            self.btn_play.configure(state="normal")
            self.btn_prev.configure(state="normal")
            self.btn_next.configure(state="normal")
            self.page_entry.configure(state="normal")

            # Load target page
            self.load_page(target_page)
            
            # Position at target sentence
            self.current_sentence_idx = min(target_sentence, max(0, len(self.sentences) - 1))
            if self.sentences:
                self.highlight_sentence(self.current_sentence_idx)
                
            self.save_bookmark()
        except Exception as e:
            import traceback
            traceback.print_exc()
            messagebox.showerror("Error", f"Failed to load PDF file:\n{e}")

    def load_page(self, page_idx):
        if not self.pdf_reader:
            return
        
        # Keep inside bounds
        self.current_page_idx = max(0, min(page_idx, self.total_pages - 1))
        
        try:
            page = self.pdf_reader.pages[self.current_page_idx]
            page_text = page.extract_text() or ""
            
            # Clean search hits
            self.clear_search()

            # Split paragraphs and sentences, inserting in textbox
            self.text_textbox.delete("1.0", "end")
            self.sentences = []
            self.sentence_indices = []

            paragraphs = page_text.split("\n\n")
            # If no double-newline paragraphs found, try single-newlines if they look distinct
            if len(paragraphs) == 1 and page_text.count("\n") > 5:
                # Simple fallback heuristic to identify paragraphs if needed
                pass

            for para in paragraphs:
                if not para.strip():
                    continue
                # Clean up hyphens at end of lines and single newlines
                para_clean = re.sub(r'(\w+)-\s*\n\s*(\w+)', r'\1\2', para)
                para_clean = re.sub(r'(?<!\n)\n(?!\n)', ' ', para_clean)
                para_clean = re.sub(r'\s+', ' ', para_clean).strip()

                if not para_clean:
                    continue

                # Tokenize into sentences
                para_sentences = re.split(r'(?<=[.!?])\s+', para_clean)
                for sentence in para_sentences:
                    sentence_clean = sentence.strip()
                    if not sentence_clean:
                        continue

                    # Insert sentence with tracking index
                    start_idx = self.text_textbox.index("insert")
                    self.text_textbox.insert("insert", sentence_clean + " ")
                    end_idx = self.text_textbox.index("insert -1c")
                    
                    self.sentences.append(sentence_clean)
                    self.sentence_indices.append((start_idx, end_idx))
                
                # Double space between paragraphs
                self.text_textbox.insert("insert", "\n\n")

            if not self.sentences:
                self.text_textbox.insert("1.0", "[Empty page or no extractable text found]")

            # Update page number widgets
            self.page_entry_var.set(str(self.current_page_idx + 1))
            self.lbl_page_total.configure(text=f"of {self.total_pages}")
            
            self.current_sentence_idx = 0
            self.update_progress_bar()
            self.set_status(f"Loaded page {self.current_page_idx + 1}")
        except Exception as e:
            import traceback
            traceback.print_exc()
            messagebox.showerror("Error", f"Failed to load page {self.current_page_idx + 1}: {e}")

    # --- Navigation Controls ---
    def prev_page(self):
        if self.pdf_reader and self.current_page_idx > 0:
            was_reading = self.is_reading and not self.is_paused
            self.stop_speech_thread(deactivate_reading=False)
            self.load_page(self.current_page_idx - 1)
            if was_reading:
                self.play_speech()

    def next_page(self):
        if self.pdf_reader and self.current_page_idx < self.total_pages - 1:
            was_reading = self.is_reading and not self.is_paused
            self.stop_speech_thread(deactivate_reading=False)
            self.load_page(self.current_page_idx + 1)
            if was_reading:
                self.play_speech()

    def on_page_entry_submit(self):
        try:
            target = int(self.page_entry_var.get()) - 1
            if self.pdf_reader and 0 <= target < self.total_pages:
                was_reading = self.is_reading and not self.is_paused
                self.stop_speech_thread(deactivate_reading=False)
                self.load_page(target)
                if was_reading:
                    self.play_speech()
            else:
                self.page_entry_var.set(str(self.current_page_idx + 1))
        except ValueError:
            self.page_entry_var.set(str(self.current_page_idx + 1))

    # --- Media Playback controls ---
    def play_speech(self):
        if not self.file_path or not self.sentences:
            return

        if self.is_reading:
            if self.is_paused:
                self.is_paused = False
                self.btn_play.configure(text="⏸ Pause", fg_color="#f39c12", hover_color="#d35400")
                if self.speech_thread:
                    self.speech_thread.resume_reading()
                self.set_status(f"Reading page {self.current_page_idx + 1}...")
            else:
                self.is_paused = True
                self.btn_play.configure(text="▶ Play", fg_color="#2ecc71", hover_color="#27ae60")
                if self.speech_thread:
                    self.speech_thread.pause_reading()
                self.set_status("Paused")
        else:
            self.is_reading = True
            self.is_paused = False
            self.btn_play.configure(text="⏸ Pause", fg_color="#f39c12", hover_color="#d35400")
            self.btn_stop.configure(state="normal")
            self.start_speech_thread()

    def stop_speech(self):
        self.is_reading = False
        self.is_paused = False
        self.btn_play.configure(text="▶ Play", fg_color="#2ecc71", hover_color="#27ae60")
        self.btn_stop.configure(state="disabled")
        self.stop_speech_thread(deactivate_reading=True)
        self.clear_highlight()
        self.set_status("Ready")

    def start_speech_thread(self):
        self.stop_speech_thread(deactivate_reading=False)
        
        voice_id = self.voice_dict[self.voice_var.get()]
        speed_rate = int(self.rate_scale.get())

        self.speech_thread = SpeechWorker(
            self, 
            self.sentences, 
            self.current_sentence_idx, 
            voice_id, 
            speed_rate
        )
        self.speech_thread.start()

    def stop_speech_thread(self, deactivate_reading=True):
        if self.speech_thread:
            self.speech_thread.stop_reading()
            self.speech_thread = None
        if deactivate_reading:
            self.is_reading = False
            self.is_paused = False

    def prev_sentence(self):
        if not self.sentences:
            return
        
        was_reading = self.is_reading and not self.is_paused
        self.stop_speech_thread(deactivate_reading=False)

        if self.current_sentence_idx > 0:
            self.current_sentence_idx -= 1
            self.highlight_sentence(self.current_sentence_idx)
            self.update_progress_bar()
            if was_reading:
                self.start_speech_thread()
        else:
            # Go back to previous page
            if self.current_page_idx > 0:
                self.load_page(self.current_page_idx - 1)
                self.current_sentence_idx = len(self.sentences) - 1 if self.sentences else 0
                if self.sentences:
                    self.highlight_sentence(self.current_sentence_idx)
                self.update_progress_bar()
                if was_reading:
                    self.start_speech_thread()

    def next_sentence(self):
        if not self.sentences:
            return

        was_reading = self.is_reading and not self.is_paused
        self.stop_speech_thread(deactivate_reading=False)

        if self.current_sentence_idx < len(self.sentences) - 1:
            self.current_sentence_idx += 1
            self.highlight_sentence(self.current_sentence_idx)
            self.update_progress_bar()
            if was_reading:
                self.start_speech_thread()
        else:
            # Move to next page
            if self.current_page_idx < self.total_pages - 1:
                self.load_page(self.current_page_idx + 1)
                self.current_sentence_idx = 0
                if self.sentences:
                    self.highlight_sentence(self.current_sentence_idx)
                self.update_progress_bar()
                if was_reading:
                    self.start_speech_thread()

    # --- UI Callbacks from Speech Worker ---
    def on_sentence_start(self, idx):
        self.current_sentence_idx = idx
        self.highlight_sentence(idx)
        self.update_progress_bar()
        self.set_status(f"Reading page {self.current_page_idx + 1}... (Sentence {idx+1}/{len(self.sentences)})")
        self.save_bookmark()

    def on_speech_finished(self):
        self.stop_speech_thread(deactivate_reading=False)
        # Advance to next page automatically
        if self.current_page_idx < self.total_pages - 1:
            self.load_page(self.current_page_idx + 1)
            self.current_sentence_idx = 0
            self.play_speech()
        else:
            self.stop_speech()
            messagebox.showinfo("Finished", "End of the document reached.")

    def on_speech_error(self, err_msg):
        self.stop_speech()
        messagebox.showerror("Text-to-Speech Error", f"Speech engine encountered an error:\n{err_msg}")

    # --- Formatting and Highlighting ---
    def highlight_sentence(self, idx):
        self.text_textbox.tag_remove("highlight", "1.0", "end")
        if 0 <= idx < len(self.sentence_indices):
            start, end = self.sentence_indices[idx]
            self.text_textbox.tag_add("highlight", start, end)
            self.text_textbox.see(start)

    def clear_highlight(self):
        self.text_textbox.tag_remove("highlight", "1.0", "end")

    # --- Save Audio and Export Text ---
    def save_audio(self):
        if not self.pdf_reader:
            messagebox.showwarning("Warning", "Please open a PDF file first.")
            return

        choice = messagebox.askyesnocancel(
            "Save Audio",
            "Would you like to save the ENTIRE BOOK to audio?\n\n(Click 'Yes' for Entire Book, 'No' for Current Page Only, or 'Cancel' to abort)"
        )
        if choice is None:
            return

        file_path = filedialog.asksaveasfilename(
            defaultextension=".mp3",
            filetypes=[("MP3 Files", "*.mp3"), ("WAV Files", "*.wav")]
        )
        if not file_path:
            return

        self.set_status("Extracting and preparing audio export...")
        self.btn_save_audio.configure(state="disabled")

        def save_thread():
            try:
                # Extract text
                if choice: # Whole PDF
                    text_content = ""
                    for idx, page in enumerate(self.pdf_reader.pages):
                        page_text = page.extract_text() or ""
                        text_content += page_text + "\n\n"
                else: # Current page
                    text_content = " ".join(self.sentences)

                if not text_content.strip():
                    self.after(0, lambda: messagebox.showerror("Error", "No text content found to save."))
                    return

                # Perform SAPI conversion
                save_engine = pyttsx3.init()
                voice_id = self.voice_dict[self.voice_var.get()]
                if voice_id:
                    save_engine.setProperty('voice', voice_id)
                save_engine.setProperty('rate', int(self.rate_scale.get()))
                
                save_engine.save_to_file(text_content, file_path)
                save_engine.runAndWait()
                
                self.after(0, lambda: messagebox.showinfo("Success", "Audio saved successfully!"))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Error", f"Failed to save audio: {e}"))
            finally:
                self.after(0, lambda: self.btn_save_audio.configure(state="normal"))
                self.after(0, lambda: self.set_status("Ready"))

        threading.Thread(target=save_thread, daemon=True).start()

    def export_text(self):
        if not self.pdf_reader:
            messagebox.showwarning("Warning", "Please open a PDF file first.")
            return

        choice = messagebox.askyesnocancel(
            "Export Text",
            "Would you like to export the ENTIRE BOOK text?\n\n(Click 'Yes' for Entire Book, 'No' for Current Page Only, or 'Cancel' to abort)"
        )
        if choice is None:
            return

        file_path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Text Files", "*.txt")]
        )
        if not file_path:
            return

        try:
            if choice:
                text_content = ""
                for page in self.pdf_reader.pages:
                    text_content += (page.extract_text() or "") + "\n\n"
            else:
                text_content = " ".join(self.sentences)

            with open(file_path, "w", encoding="utf-8") as f:
                f.write(text_content)
            messagebox.showinfo("Success", "Text exported successfully!")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to export text: {e}")

    # --- Bookmarks & History ---
    def save_bookmark(self):
        if not self.file_path:
            return
        
        try:
            history = {}
            if os.path.exists(HISTORY_FILE):
                with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                    try:
                        history = json.load(f)
                    except json.JSONDecodeError:
                        history = {}

            recent = history.get("recent_books", [])
            # Filter duplicates
            recent = [b for b in recent if b["file_path"] != self.file_path]
            
            recent.insert(0, {
                "file_path": self.file_path,
                "file_name": os.path.basename(self.file_path),
                "last_page": self.current_page_idx,
                "last_sentence": self.current_sentence_idx,
                "timestamp": time.time()
            })

            history["recent_books"] = recent[:5]  # Cap list to 5 recent books
            
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(history, f, indent=4)

            self.update_recent_books_dropdown()
        except Exception as e:
            print(f"Failed to save history: {e}")

    def update_recent_books_dropdown(self):
        if not os.path.exists(HISTORY_FILE):
            self.recent_books_combo.configure(values=["No recent books"])
            self.recent_books_combo.set("No recent books")
            return

        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                history = json.load(f)
            
            recent = history.get("recent_books", [])
            if not recent:
                self.recent_books_combo.configure(values=["No recent books"])
                self.recent_books_combo.set("No recent books")
                return

            display_list = []
            self.recent_books_map = {}
            for book in recent:
                display_str = f"{book['file_name']} (Page {book['last_page'] + 1})"
                display_list.append(display_str)
                self.recent_books_map[display_str] = book

            self.recent_books_combo.configure(values=display_list)
            self.recent_books_combo.set("Select a recent book...")
        except Exception as e:
            print(f"Error reading history: {e}")

    def on_recent_book_selected(self, selected_value):
        if selected_value in ["Select a recent book...", "No recent books"]:
            return
        
        book_data = self.recent_books_map.get(selected_value)
        if book_data:
            file_path = book_data["file_path"]
            page_idx = book_data["last_page"]
            sentence_idx = book_data["last_sentence"]

            if os.path.exists(file_path):
                self.open_pdf_file(file_path, target_page=page_idx, target_sentence=sentence_idx)
            else:
                messagebox.showerror("Error", f"Could not locate PDF file:\n{file_path}")

    # --- Search Engine ---
    def search_text(self):
        query = self.search_entry.get().strip()
        if not query:
            return

        self.text_textbox.tag_remove("search_match", "1.0", "end")
        
        start_pos = "1.0"
        matches = 0
        
        while True:
            # Perform text search via internal tkinter widget
            start_pos = self.text_textbox.search(query, start_pos, stopindex="end", nocase=True)
            if not start_pos:
                break
            
            end_pos = f"{start_pos} + {len(query)}c"
            self.text_textbox.tag_add("search_match", start_pos, end_pos)
            
            if matches == 0:
                self.text_textbox.see(start_pos) # Focus first match
                
            start_pos = end_pos
            matches += 1

        # Configure style
        mode = ctk.get_appearance_mode()
        bg = "#d9534f" if mode == "Dark" else "#ff9999"
        fg = "white" if mode == "Dark" else "black"
        self.text_textbox.tag_config("search_match", background=bg, foreground=fg)

        if matches > 0:
            self.set_status(f"Found {matches} matches for '{query}'")
        else:
            self.set_status(f"No matches found for '{query}'")

    def clear_search(self):
        self.search_entry.delete(0, tk.END)
        self.text_textbox.tag_remove("search_match", "1.0", "end")
        self.set_status("Ready")

# --- App entry point ---
if __name__ == "__main__":
    app = AudioBookApp()
    app.mainloop()
