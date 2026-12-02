import type { CSSProperties } from "react";

export default function SectionTitle({ en, title }: { en: string; title: string }) {
  return (
    <div className="section-title">
      <h1>{title}</h1>
      <div className="section-lettering" aria-hidden="true">
        <span className="section-en" lang="en" style={{ "--letters": en.length } as CSSProperties}>{en}</span>
      </div>
    </div>
  );
}
