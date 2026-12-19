import { describeFact, list, type FactData, type Section } from "@/lib/profile";

/** A fact's content: title, detail line, and any description or bullet points. */
export function FactView({ section, data }: { section: Section; data: FactData }) {
  const { title, detail } = describeFact(section, data);
  const description = typeof data.description === "string" ? data.description : null;
  const highlights = list(data, "highlights");
  return (
    <div className="min-w-0 text-sm">
      <p className={section === "summary" ? "whitespace-pre-line" : "font-medium"}>{title}</p>
      {detail && <p className="text-muted-foreground">{detail}</p>}
      {description && <p className="mt-1 whitespace-pre-line">{description}</p>}
      {highlights.length > 0 && (
        <ul className="mt-1 list-disc pl-5">
          {highlights.map((h, i) => (
            <li key={i}>{h}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
