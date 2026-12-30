// SPDX-License-Identifier: AGPL-3.0-only
// The "i" button: notes about a view are kept behind it instead of printed above the content.
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { IconInfo, IconX } from "../icons";

export default function Info({ label, closeLabel, children, side = "down" }: { label: string; closeLabel: string; children: ReactNode; side?: "down" | "up" }) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLSpanElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    const away = (event: PointerEvent) => {
      if (!wrap.current?.contains(event.target as Node)) setOpen(false);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("keydown", key);
    };
  }, [open]);
  return (
    <span className={`info info-${side}`} ref={wrap}>
      <button
        type="button" className="icon-btn info-btn" aria-label={label} title={label} aria-expanded={open} aria-controls={id}
        onClick={() => setOpen((value) => !value)}
      >
        <IconInfo />
      </button>
      {open && (
        <div className="info-pop" id={id} role="dialog" aria-label={label}>
          <button type="button" className="icon-btn info-close" aria-label={closeLabel} onClick={() => setOpen(false)}><IconX /></button>
          {children}
        </div>
      )}
    </span>
  );
}
