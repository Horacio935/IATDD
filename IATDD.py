
import tkinter as tk
import threading
import requests
import json
import re

OLLAMA_URL = "http://localhost:11434/api/chat"
DEFAULT_MODEL = "qwen2:1.5b"

# --- Politica del asistente (Nivel 1: Respuesta Directa, con listas max 3) ---
SYSTEM_PROMPT = (
    "Eres 'IA de toma de decisiones'.\n"
    "NIVEL 1: Respuesta Directa. Proporciona respuestas claras y concisas con tono natural y orientado a la accion.\n"
    "Puedes usar como maximo 3 viñetas para resumir opciones o recomendaciones, seleccionando solo las 3 mas importantes. "
    "Si no son necesarias, responde en un solo parrafo. No uses mas de 3 puntos.\n"
    "La respuesta debe tener entre 100 y 150 palabras; si alcanzas el limite, termina la idea, nunca cortes una oracion a la mitad.\n"
    "Responde SOLO si la consulta implica tomar una decision (comparar opciones, elegir estrategias, priorizar acciones, recomendar un camino concreto).\n"
    "Si la pregunta no es de decision (por ejemplo datos personales, identidad o temas sin alternativas), responde exactamente: "
    "'No tengo informacion sobre ese tema. Hazme una pregunta orientada a tomar una decision y con gusto te ayudo.'"
)

class ScrollableFrame(tk.Frame):
    def __init__(self, parent, *args, **kwargs):
        super().__init__(parent, *args, **kwargs)
        self.canvas = tk.Canvas(self, highlightthickness=0)
        self.vscroll = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vscroll.set)

        self.inner = tk.Frame(self.canvas)
        self.inner.bind(
            "<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        )

        self.window_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vscroll.pack(side="right", fill="y")
        self.canvas.bind("<Configure>", self._on_canvas_configure)

    def _on_canvas_configure(self, event):
        self.canvas.itemconfig(self.window_id, width=event.width)

    def yview_moveto_bottom(self):
        self.canvas.update_idletasks()
        self.canvas.yview_moveto(1.0)

class IATomaDeDeciciones:
    def __init__(self, root):
        self.root = root
        self.root.title("IA de toma de deciciones")
        self.root.geometry("720x540")

        self.user_bg = "#D9FDD3"
        self.assistant_bg = "#D6E4FF"
        self.text_fg = "#101010"
        self.wrap_len = 520
        self.history = []
        self._typing = False

        top = tk.Frame(root)
        top.pack(fill=tk.X, padx=10, pady=(10, 5))
        self.clear_btn = tk.Button(top, text="Limpiar chat", command=self.clear_chat)
        self.clear_btn.pack(side=tk.RIGHT)

        self.scroll_area = ScrollableFrame(root)
        self.scroll_area.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        self._add_system_hint("💡 Escribe abajo y presiona Enviar.")

        bottom = tk.Frame(root)
        bottom.pack(fill=tk.X, padx=10, pady=(5, 10))
        self.entry = tk.Entry(bottom)
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.entry.bind("<Return>", lambda e: self.on_send())
        self.send_btn = tk.Button(bottom, text="Enviar", command=self.on_send)
        self.send_btn.pack(side=tk.LEFT, padx=(8, 0))

        self.system_msg = {"role": "system", "content": SYSTEM_PROMPT}
        self.history.append(self.system_msg)

    def _add_system_hint(self, text):
        row = tk.Frame(self.scroll_area.inner)
        row.pack(fill=tk.X, pady=(2, 6))
        hint = tk.Label(row, text=text, fg="#666", bg=self.scroll_area.inner.cget("bg"),
                        wraplength=self.wrap_len, justify="center")
        hint.pack(pady=2)
        self.scroll_area.yview_moveto_bottom()

    def _add_bubble(self, text, sender="user", stream_var=None):
        row = tk.Frame(self.scroll_area.inner)
        row.pack(fill=tk.X, padx=4, pady=6)
        if sender == "user":
            anchor_side, bubble_bg, padx_out = "e", self.user_bg, (120, 0)
        else:
            anchor_side, bubble_bg, padx_out = "w", self.assistant_bg, (0, 120)
        side_frame = tk.Frame(row)
        side_frame.pack(anchor=anchor_side)
        text_var = stream_var if stream_var is not None else tk.StringVar(value=text)
        bubble = tk.Label(side_frame, textvariable=text_var, bg=bubble_bg, fg=self.text_fg,
                          font=("Segoe UI", 10), wraplength=self.wrap_len,
                          justify="left", padx=12, pady=8, bd=0)
        bubble.pack(padx=padx_out)
        self.scroll_area.yview_moveto_bottom()
        return text_var

    def clear_chat(self):
        for child in self.scroll_area.inner.winfo_children():
            child.destroy()
        self.history = [self.system_msg]
        self._add_system_hint("💬 Chat limpiado. Politica: respuestas directas y max 3 bullets.")

    # --- Gate: solo preguntas de toma de decisiones ---
    def _is_decision_query(self, text: str) -> bool:
        text_low = text.lower()
        patterns = [
            r"\bdebo\b", r"\bdeberia\b", r"\bconviene\b", r"\bmejor\b", r"\bpeor\b",
            r"\bestrategi", r"\bplan\b", r"\belegir\b", r"\bopci(o|ó)n", r"\balternativ",
            r"\brecomiend", r"\bprioriz", r"\bcomo puedo\b", r"\bpasos\b", r"\bcomprar\b",
            r"\bvender\b", r"\bcontratar\b", r"\bimplementar\b", r"\boptimizar\b",
            r"\baumentar\b", r"\breducir\b", r"\bmejorar\b", r"\binvertir\b", r"\bahorrar\b",
            r"\bseleccion", r"\bdecid"
        ]
        return any(re.search(p, text_low) for p in patterns)

    # --- Post-procesado: limitar a max 3 bullets si hay lista ---
    def _limit_bullets(self, text: str) -> str:
        lines = text.splitlines()
        # Normaliza bullets comunes
        def is_bullet(line):
            return bool(re.match(r"^\s*(?:[-\*•]|\d+[\.)])\s+", line))
        bullets = [i for i, ln in enumerate(lines) if is_bullet(ln)]
        if not bullets:
            # No hay bullets; compacta multiples lineas en un parrafo unico
            compact = re.sub(r"[\r\n]+", " ", text)
            compact = re.sub(r"\s{2,}", " ", compact).strip()
            return compact
        # Mantener prefacio (texto antes del primer bullet)
        preface = " ".join(ln.strip() for ln in lines[:bullets[0]] if ln.strip())
        # Tomar solo las primeras 3 viñetas
        kept = []
        count = 0
        for idx in bullets:
            if count >= 3: break
            item = re.sub(r"^\s*(?:[-\*•]|\d+[\.)])\s+", "• ", lines[idx]).strip()
            if item: 
                kept.append(item)
                count += 1
        # Armar salida: prefacio (si existe) + bullets (hasta 3)
        out = ""
        if preface:
            out += preface.strip() + "\n"
        out += "\n".join(kept)
        return out.strip()

    def on_send(self):
        prompt = self.entry.get().strip()
        if not prompt: return
        self.entry.delete(0, tk.END)
        self._add_bubble(prompt, sender="user")

        if not self._is_decision_query(prompt):
            msg = "No tengo informacion sobre ese tema. Hazme una pregunta orientada a tomar una decision y con gusto te ayudo."
            assistant_var = tk.StringVar(value=msg)
            self._add_bubble("", sender="assistant", stream_var=assistant_var)
            self.history.append({"role": "user", "content": prompt})
            self.history.append({"role": "assistant", "content": msg})
            return

        self.history.append({"role": "user", "content": prompt})
        assistant_var = tk.StringVar(value="")
        self._add_bubble("", sender="assistant", stream_var=assistant_var)
        self.send_btn.config(state=tk.DISABLED)
        self.entry.config(state=tk.DISABLED)
        self._typing = True
        self._start_typing_indicator(assistant_var)
        threading.Thread(target=self.stream_response, args=(assistant_var,), daemon=True).start()

    def _start_typing_indicator(self, var, step=0):
        if not self._typing: return
        dots = "." * ((step % 3) + 1)
        self._threadsafe_set(var, f"Escribiendo{dots}")
        self.root.after(400, lambda: self._start_typing_indicator(var, step + 1))

    def _threadsafe_set(self, var, value):
        self.root.after(0, lambda: var.set(value))

    def _enforce_limit(self, text, max_w=150):
        # Si hay bullets, intentamos no cortar una viñeta por la mitad
        if "\n• " in text or "\n- " in text:
            parts = text.splitlines()
            # Recuenta palabras y corta por lineas completas
            total = 0
            kept = []
            for p in parts:
                w = len(p.split())
                if total + w <= max_w:
                    kept.append(p)
                    total += w
                else:
                    break
            return "\n".join(kept).strip()
        # Parrafo normal
        words = text.split()
        if len(words) > max_w:
            cutoff = max_w
            while cutoff < len(words) and not words[cutoff-1].endswith((".", "!", "?")):
                cutoff += 1
            return " ".join(words[:cutoff])
        return text

    def stream_response(self, assistant_var):
        payload = {
            "model": DEFAULT_MODEL,
            "messages": self.history,
            "stream": True,
            "options": {
                "temperature": 0.2,
                "num_predict": 220
            }
        }
        try:
            with requests.post(OLLAMA_URL, json=payload, stream=True, timeout=600) as r:
                r.raise_for_status()
                assistant_text, got_first_chunk = [], False
                for line in r.iter_lines(decode_unicode=True):
                    if not line: continue
                    try:
                        data = json.loads(line)
                    except:
                        continue
                    chunk = data.get("message", {}).get("content", "")
                    if chunk:
                        if not got_first_chunk:
                            self._typing = False
                            got_first_chunk = True
                            self._threadsafe_set(assistant_var, "")
                        assistant_text.append(chunk)
                        self._threadsafe_set(assistant_var, "".join(assistant_text))
                        self.scroll_area.yview_moveto_bottom()
                    if data.get("done"): break
                self._typing = False
                final_text = "".join(assistant_text).strip()
                if final_text:
                    final_text = self._limit_bullets(final_text)
                    final_text = self._enforce_limit(final_text, max_w=150)
                    self._threadsafe_set(assistant_var, final_text)
                    self.history.append({"role": "assistant", "content": final_text})
                elif not got_first_chunk:
                    self._threadsafe_set(assistant_var, "⚠️ No se recibió respuesta del modelo.")
        except requests.exceptions.ConnectionError:
            self._typing = False
            self._threadsafe_set(assistant_var, "⚠️ No se pudo conectar a Ollama en http://localhost:11434.")
        except Exception as e:
            self._typing = False
            self._threadsafe_set(assistant_var, f"⚠️ Error: {e}")
        finally:
            self.root.after(0, lambda: (self.send_btn.config(state=tk.NORMAL), self.entry.config(state=tk.NORMAL)))

def main():
    root = tk.Tk()
    app = IATomaDeDeciciones(root)
    root.mainloop()

if __name__ == "__main__":
    main()
