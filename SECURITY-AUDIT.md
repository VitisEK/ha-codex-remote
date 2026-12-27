# Výchozí bezpečnostní nálezy a jejich stav

Tento přehled popisuje přenosný zdroj bez údajů o konkrétní instalaci. Nezávislé kontroly se řídí [metodikou bezpečnostní kontroly](SECURITY-REVIEW.md).

| Nález | Stav ve zdroji |
|---|---|
| A1 · Terminál a prohlížeč sdílejí síť kontejneru | Terminál používá chráněný Unix socket. Přístup přes Ingress se nadále kontroluje. |
| A2 · Codex ovládá sdílený Chromium | Otevřeno. Při použití správcovského profilu může Codex jednat v jeho relaci. |
| A3 · Ochrana procesů a kontejneru | Od PID 1 platí NoNewPrivs a zděděný filtr seccomp. Profily Dockeru a AppArmor na úrovni kontejneru závisí na hostiteli. |
| A4 · Historie a odvolání oprávnění | Webové párování má omezenou historii bez kódů a odkazů. Relace mobilního Codexu má vlastní autorizační proces. |
| A5 · Opakované vytváření párovacích kódů | Panel omezuje souběh a frekvenci. Ruční příkaz z terminálu používá vlastní cestu. |
| A6 · Závislosti obrazu | Kontrola je součástí [postupu vydání](RELEASE-SECURITY.md). Poslední kontrolovaný obraz tímto postupem neprošel. |
| A7 · Odchozí přístup k důvěrným službám | Otevřeno. Oddělení místní sítě se řeší mimo doplněk. |
| A8 · Trvalé relace a vybrané YAML | Profil je trvalý. Přepínač YAML je vypnutý a umožňuje pouze výslovně vybrané kopie pro čtení. Kopie mohou obsahovat tajné údaje vložené přímo do YAML. |

Ověření jedné konfigurace nebo jednotlivého obrazu nelze přenést na jiné instalace bez opakované kontroly.
