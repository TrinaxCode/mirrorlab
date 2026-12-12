import { useCallback, useState } from "react";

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
import { StudioDemo } from "./StudioDemo";
import { ToastHost } from "./Toast";

/**
 * The browser demo page: opens with MirrorLab Studio in the browser, with the
 * legacy WebGL filter playground available lower down under "More effects".
 */
export default function DemoApp({ lang }: { lang: Lang }) {
  const strings = STRINGS[lang];
  const [showEffects, setShowEffects] = useState(false);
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
      <section id="studio" aria-labelledby="studio-heading" className="pt-8 pb-14 sm:pt-10 sm:pb-16">
        <div className="wrap">
          <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
            <div>
              <h2 id="studio-heading" className="heading text-3xl sm:text-4xl">
                {strings.demo.title}
              </h2>
              <p className="measure mt-2 text-base text-ink-soft">{strings.demo.subtitle}</p>
            </div>
          </div>
          <StudioDemo lang={lang} onNotify={push} />
        </div>
      </section>

      <Section
        id="more-effects"
        title={strings.studio.moreEffects.title}
        subtitle={strings.studio.moreEffects.subtitle}
        wide
      >
        <div>
          <button
            type="button"
            onClick={() => setShowEffects((prev) => !prev)}
            aria-expanded={showEffects}
            className="btn btn-quiet"
          >
            {showEffects ? strings.studio.moreEffects.close : strings.studio.moreEffects.open}
          </button>
        </div>

        {showEffects ? (
          <div className="mt-8">
            <DemoSection
              strings={strings}
              lang={lang}
              filterId={filterId}
              onSelectFilter={selectFilter}
              onToggleLang={toggleLang}
              notify={push}
            />
            <div className="mt-10">
              <FilterGallery strings={strings} lang={lang} activeId={filterId} onSelect={selectFilter} />
            </div>
          </div>
        ) : null}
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
