# ✦ MindCraft

**MindCraft** is a hybrid Online/Offline multimodal AI desktop assistant built with **PyQt6**. It combines fast cloud intelligence via **Google Gemini** with a zero-download local pipeline powered by **Ollama (`llama3.2:3b`)**, native Windows WinRT OCR, and a self-updating long-term memory system.

---

## ✨ Key Features

* **Dual-Mode Brain (Online & Offline):**
  * **Online Mode:** Connects to Google Gemini models (`gemini-3.8-flash`, `gemini-3.5-flash-lite`, `gemini-3.6-flash`) for multimodal vision, PDF/document understanding, and image generation (`gemini-nano-banana-2.1`, `gemini-3.1-flash-image`).
  * **Offline Mode:** Runs 100% locally via Ollama (`llama3.2:3b`) with automatic fallback if no API key or internet connection is available.
* **Zero-Download Offline Vision & Document Pipeline:**
  * Uses **Windows 10/11 native WinRT OCR** via PowerShell to extract text from screenshots and images with zero extra model downloads.
  * Extracts image metadata (resolution, orientation, brightness, dominant hex colors, EXIF tags) via **Pillow** so the local text model understands visual context.
  * Parses `.pdf`, `.docx`, and code/text files directly into context.
* **Self-Updating Long-Term Memory (`memory.py`):**
  * Automatically extracts and persists user facts, preferences, and custom rules into `core_memory.json` using inline memory tags (`[USER_NAME]`, `[AI_NAME]`, `[PREF]`, `[MEM]`, `[FORGET]`).
  * Includes a built-in live JSON memory editor inside **Settings → Memory**.
* **Multimodal Chat Interface (`main - Copy.py`):**
  * Dark-mode PyQt6 interface with persistent chat history (`chats.json`), chat renaming/deletion, and session restoration (`last_state.json`).
  * `+` attachment menu supporting file uploads, folder selection, clipboard screenshot pasting, and quick tool modes (**Create image**, **Canvas**).

---

## 🗂️ Project Structure

```text
MindCraft/
├── main - Copy.py      # Main PyQt6 desktop application, UI, chat manager, and multimodal bubbles
├── brain.py            # Gemini API integration, image generation, Windows OCR, and Ollama pipeline
├── memory.py           # Self-updating long-term memory engine and persona prompt builder
├── main.py             # Early Part 1 prototype build
├── core_memory.json    # Persistent user facts, AI persona name, and rules
├── settings.json       # App configuration (theme, API key, active tools)
└── chats.json          # Saved conversation history and attachment references
