import { X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api";

let tagCache: string[] | null = null;

/** Chip input with autocomplete from existing tags. */
export function TagInput({ value, onChange, placeholder = "Add a tag…", autoFocus }: { value: string[]; onChange: (t: string[]) => void; placeholder?: string; autoFocus?: boolean }) {
  const [text, setText] = useState("");
  const [all, setAll] = useState<string[]>(tagCache ?? []);
  useEffect(() => {
    api.tags().then((t) => {
      tagCache = t.map((x) => x.name);
      setAll(tagCache);
    });
  }, []);
  const add = (t: string) => {
    const v = t.trim();
    if (v && !value.some((x) => x.toLowerCase() === v.toLowerCase())) onChange([...value, v]);
    setText("");
  };
  const suggestions = text ? all.filter((t) => t.toLowerCase().includes(text.toLowerCase()) && !value.includes(t)).slice(0, 6) : [];
  return (
    <div className="tag-input">
      <div className="chips">
        {value.map((t) => (
          <span key={t} className="chip">
            {t}
            <button aria-label={`Remove tag ${t}`} onClick={() => onChange(value.filter((x) => x !== t))}>
              <X size={12} />
            </button>
          </span>
        ))}
        <input
          className="chip-input"
          value={text}
          placeholder={placeholder}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === ",") {
              e.preventDefault();
              add(text);
            } else if (e.key === "Backspace" && !text && value.length) onChange(value.slice(0, -1));
          }}
          onBlur={() => add(text)}
          autoFocus={autoFocus}
          aria-label="Add tag"
        />
      </div>
      {suggestions.length > 0 && (
        <div className="suggest">
          {suggestions.map((s) => (
            <button key={s} onMouseDown={(e) => (e.preventDefault(), add(s))}>
              {s}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
