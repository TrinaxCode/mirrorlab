import { useCallback } from "react";

import { STORAGE_KEYS, useLocalStorage } from "../hooks/useLocalStorage";
import { useToasts } from "../hooks/useToasts";
import { DEFAULT_FILTER_ID, FILTER_BY_ID, filterLabel, getFilter } from "../lib/filters";
import { STRINGS, nextLang, type Lang } from "../lib/i18n";
import { routeFor } from "../lib/seo";
import { DemoSection } from "./DemoSection";
import { ExpressionTable } from "./ExpressionTable";
import { FilterGallery } from "./FilterBar";
import { GestureGuide } from "./GestureGuide";
import { Section } from "./Section";
import { ShortcutsTable } from "./ShortcutsTable";
import { ToastHost } from "./Toast";

/** The browser playground: the one part of the site that needs React. */
export default function DemoApp({ lang }: { lang: Lang }) {
  const strings = STRINGS[lang];
  const [filterId, setFilterId] = useLocalStorage<string>(STORAGE_KEYS.filter, DEFAULT_FILTER_ID, {
    parse: (value) => (typeof value === "string" && FILTER_BY_ID.has(value) ? value : null),
  });
  const { toasts, push, dismiss } = useToasts();

  const toggleLang = useCallback(() => {
    window.location.assign(routeFor("demo", nextLang(lang)));
  }, [lang]);

  /** Single entry point for filter changes, so every path announces itself. */
  const selectFilter = useCallback(
    (id: string) => {
      const filter = getFilter(id);
      setFilterId(filter.id);
      push({ emoji: filter.emoji, title: `${STRINGS[lang].toast.filterChanged}: ${filterLabel(filter, lang)}` });
    },
    [lang, push, setFilterId],
  );

  return (
    <>
      <DemoSection
        strings={strings}
        lang={lang}
        filterId={filterId}
        onSelectFilter={selectFilter}
        onToggleLang={toggleLang}
        notify={push}
      />
      <Section id="filters" title={strings.gallery.title} subtitle={strings.gallery.subtitle}>
        <FilterGallery strings={strings} lang={lang} activeId={filterId} onSelect={selectFilter} />
      </Section>
      <Section id="privacy" title={strings.privacy.title} subtitle={strings.privacy.subtitle}>
        <ul className="flex flex-col gap-6">
          {strings.privacy.facts.map((fact) => (
            <li key={fact.title}>
              <h3 className="text-xl font-semibold">{fact.title}</h3>
              <p className="measure mt-1 leading-relaxed text-ink-soft">{fact.body}</p>
            </li>
          ))}
        </ul>
      </Section>
      <Section id="reference" title={strings.reference.title} subtitle={strings.reference.subtitle}>
        <GestureGuide strings={strings} lang={lang} />
        <ExpressionTable strings={strings} lang={lang} />
        <ShortcutsTable strings={strings} />
      </Section>
      <ToastHost toasts={toasts} onDismiss={dismiss} label={strings.toast.gesture} />
    </>
  );
}
