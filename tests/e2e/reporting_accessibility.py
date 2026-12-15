"""Targeted, rendered Stage 06 checks; not an automated WCAG conformance statement.

Called after real financial journeys. Never return text, DOM fragments, screenshots,
tokens or URLs from this helper. Fail closed if its supported solid-surface model
cannot resolve a sampled color. Manual review remains necessary for charts, user
comprehension, real assistive technologies, and elements outside this sample.
"""
# Relative luminance and contrast ratios: https://www.w3.org/TR/WCAG22/#dfn-relative-luminance
# Large CSS-pixel text threshold: 18pt, or 14pt bold; 1pt = 96/72 CSS pixels.
CHECK = r"""() => {
  const root = document.querySelector('dialog[open]') || document.querySelector('main');
  if (!root) return {error:'no reporting surface'};
  const visible = e => e.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})
      && e.getClientRects().length > 0;
  const interactive = 'a[href],button,input:not([type="hidden"]),select,textarea,summary,[tabindex]';
  // The decorative Recharts subtree must not expose a keyboard stop while
  // its semantic alternative is the exact values table.
  for (const el of root.querySelectorAll(interactive)) {
    if (visible(el) && !el.matches(':disabled') && el.tabIndex >= 0
        && el.closest('[aria-hidden="true"]')) return {error:'keyboard stop in aria-hidden subtree'};
  }
  const color = css => {
    const match = /^rgba?\(([^)]+)\)$/.exec(css);
    if (!match) return null;
    const v = match[1].split(/[,\s/]+/).filter(Boolean).map(Number);
    if (![3,4].includes(v.length) || v.some(x=>!Number.isFinite(x))) return null;
    return v.length === 3 ? [...v,1] : v;
  };
  const over = (fg,bg) => fg.slice(0,3).map((c,i)=>c*fg[3]+bg[i]*(1-fg[3]));
  function backdrop(el) {
    const layers = [];
    for (let node=el; node; node=node.parentElement) {
      const st=getComputedStyle(node), c=color(st.backgroundColor);
      if (!c || st.backgroundImage !== 'none' || st.opacity !== '1') return null;
      layers.push(c);
      if (c[3] === 1) break;
    }
    return layers.reverse().reduce((bg,fg)=>over(fg,bg),[255,255,255]);
  }
  const lin = s => {const v=s/255; return v<=0.04045 ? v/12.92 : ((v+0.055)/1.055)**2.4};
  const lum = rgb => rgb.map(lin).reduce((n,v,i)=>n+v*[0.2126,0.7152,0.0722][i],0);
  let checked=0, lowest=Infinity;
  const selectors = ['h1','h2','h3','p.muted','.r-description','.r-money','.r-status',
    '.r-link','.r-text-action','.btn', 'dt','dd','summary','[role="alert"]','[role="status"]'];
  for (const el of root.querySelectorAll(selectors.join(','))) {
    // Do not test a disabled controller, a hidden details body, an icon, or a
    // container whose actual text is only in differently styled descendants.
    if (!visible(el) || el.closest('[aria-hidden="true"],[inert],:disabled')
        || !Array.from(el.childNodes).some(n=>n.nodeType===Node.TEXT_NODE && n.textContent.trim())) continue;
    const st=getComputedStyle(el), bg=backdrop(el), fg=color(st.color);
    if (!fg || !bg) return {error:'sample uses unsupported color or background'};
    const a=lum(over(fg,bg)), b=lum(bg), ratio=(Math.max(a,b)+0.05)/(Math.min(a,b)+0.05);
    const size=parseFloat(st.fontSize), bold=Number(st.fontWeight)>=700;
    const minimum=(size>=24 || (bold && size >= 14*96/72)) ? 3 : 4.5;
    if (ratio<minimum) return {error:'insufficient rendered text contrast',ratio,minimum};
    checked++; lowest=Math.min(lowest,ratio);
  }
  return {checked,lowest};
}"""


def check_reporting_accessibility(page):
    """Check current reporting surface at its actual viewport. Only anonymous counts escape."""
    # Recharts/ResizeObserver may settle a frame after the viewport changes.
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    result = page.evaluate(CHECK)
    if result.get("error"):
        raise AssertionError(result["error"])
    if result["checked"] < 1:
        raise AssertionError("no rendered financial heading, status, amount or action was sampled")
    dialog = page.locator("dialog[open]")
    surface = dialog.first if dialog.count() else page.locator("main").first
    for role in ("button", "textbox", "combobox", "checkbox"):
        if surface.get_by_role(role, name="", exact=True).count():
            raise AssertionError("unnamed reporting control: " + role)
    return result["checked"]
