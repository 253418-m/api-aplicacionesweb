"""Estilos estructurales del layout product-v1. El lienzo aporta el contenido."""

PRODUCT_STYLE = """
body.cms-product { --product-ink:#123b33; --product-deep:#0d312b; --product-action:#09675b; --product-line:#cbded7; background:#f6fbf8; color:var(--product-ink); }
.cms-product #quarto-content { display:block; }
.cms-product main.content { width:min(calc(100% - 2rem), 1240px); max-width:none; margin-inline:auto; padding-inline:0; }
.cms-product .landing-navigation { position:relative; z-index:1; border-bottom:1px solid var(--product-line); padding:.8rem 0; }
.cms-product .landing-brand { color:var(--product-deep); font-weight:850; }
.cms-product .landing-navigation a:last-child:not(.landing-brand) { padding:0 .9rem; border-radius:.6rem; color:white; background:var(--product-action); }
.cms-product .landing-hero { display:grid; grid-template-columns:minmax(0,1fr); padding:clamp(1.65rem,4vw,4rem); margin:clamp(1rem,3vw,2rem) 0; gap:clamp(1rem,3vw,3rem); border:1px solid var(--product-line); border-radius:1.4rem; background:radial-gradient(ellipse at right top,#cde8dc,transparent 62%),#ecf7f1; }
.cms-product .landing-hero:has(.landing-hero-media) { grid-template-columns:minmax(0,.95fr) minmax(0,1.05fr); }
.cms-product .landing-hero h1 { color:var(--product-deep); max-width:16ch; font-size:clamp(2.35rem,5vw,4.85rem); line-height:1; letter-spacing:-.058em; margin-bottom:1.1rem; }
.cms-product .landing-hero-copy p { color:#345d54; }
.cms-product .landing-hero-copy p a { margin-bottom:.35rem; }
.cms-product .landing-hero-copy a[href="#funciones"], .cms-product .landing-hero-copy a[href="#flujo"] { display:none; }
.cms-product .landing-hero-media { grid-row:auto; min-width:0; }
.cms-product .landing-hero-media img, .cms-product .product-demo img, .cms-product .product-media-card img { display:block; width:100%; max-width:none; height:auto; aspect-ratio:auto; object-fit:contain; border-radius:.7rem; border:1px solid #bdcfc8; box-shadow:0 12px 28px #1842391b; }
.cms-product .landing-section { padding-block:clamp(2rem,5vw,4.5rem); border-bottom:1px solid var(--product-line); }
.cms-product .landing-section h2 { color:var(--product-deep); letter-spacing:-.035em; font-size:clamp(1.75rem,3.3vw,2.85rem); }
.cms-product .landing-card { border-color:var(--product-line); border-left:1px solid var(--product-line); padding:clamp(1rem,2vw,1.45rem); border-radius:.85rem; }
.cms-product #funciones .landing-card { border-left:1px solid var(--product-line); }
.cms-product .product-feature::before { content:''; display:block; width:2rem; height:2rem; margin-bottom:.9rem; border-radius:.55rem; background:#e4f1eb center/1.15rem no-repeat url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%230c6558' stroke-width='1.8'%3E%3Cpath d='M4 4h16v16H4zM4 9h16M9 9v11'/%3E%3C/svg%3E"); }
.cms-product #funciones .landing-card-grid { grid-template-columns:repeat(3,minmax(0,1fr)); align-items:stretch; }
.cms-product .product-feature:nth-child(2)::before { background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%230c6558' stroke-width='1.8'%3E%3Cpath d='m4 17 2 3 4-1 9-12-4-3-9 12zM13 6l4 3'/%3E%3C/svg%3E"); }
.cms-product .product-feature:nth-child(3)::before { background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%230c6558' stroke-width='1.8'%3E%3Cpath d='M4 4h16v16H4zM8 8h8M8 12h8M8 16h5'/%3E%3C/svg%3E"); }
.cms-product .landing-hero { background:radial-gradient(ellipse at 90% 18%,#246456,transparent 70%),#0d312b; color:#fff; }
.cms-product .landing-hero h1 { color:#fff; }
.cms-product .landing-hero-copy p,.cms-product .landing-hero-media figcaption { color:#d4efe5; }
.cms-product .landing-hero-copy p a:first-child { background:#b9f2da; color:#0d312b; border-color:#b9f2da; }
.cms-product .product-media-card { grid-column:1/-1; display:grid; gap:clamp(1rem,3vw,2.75rem); grid-template-columns:minmax(0,2fr) minmax(0,3fr); align-items:center; padding:clamp(1rem,4vw,3rem); background:#e8f4ee; }
.cms-product .feature-copy,.cms-product .feature-visual { min-width:0; }
.cms-product .feature-copy h3 { font-size:clamp(1.5rem,3vw,2.35rem); line-height:1.12; }
.cms-product .feature-visual :is(p,figure,.quarto-figure) { margin:0; }
.cms-product .feature-visual a { display:inline-block; margin-top:.6rem; font-size:.8rem; color:#315d53; }
.cms-product .feature-copy ul { list-style:none; padding:0; display:grid; gap:.7rem; }
.cms-product .feature-copy li { display:flex; gap:.65rem; align-items:baseline; font-size:.92rem; line-height:1.45; }
.cms-product .feature-copy li::before { content:"▣"; flex:none; color:#0a695a; }
.cms-product .feature-copy li:nth-child(2)::before { content:"↻"; }
.cms-product .feature-copy li:nth-child(3)::before { content:"⌕"; }
.cms-product .feature-copy li:nth-child(4)::before { content:"✦"; }
.cms-product .product-demo { background:#edf7f1; padding-inline:clamp(1rem,4vw,2.75rem); border-radius:1rem; margin-block:1rem; }
.cms-product .product-demo .landing-card-grid { grid-template-columns:repeat(2,minmax(0,1fr)); }
.cms-product #flujo .landing-card-grid { counter-reset:flow; }
.cms-product #flujo .landing-card::before { counter-increment:flow; content:counter(flow); display:grid; place-items:center; width:2.2rem; height:2.2rem; margin-bottom:1rem; border-radius:50%; background:#e3f1eb; color:var(--product-deep); font-weight:750; }
.cms-product #acceso { margin-block:2rem; padding:clamp(1.3rem,4vw,3rem); border:0; border-radius:1rem; background:var(--product-deep); color:#e7fff2; }
.cms-product #acceso h2, .cms-product #acceso p { color:inherit; }
.cms-product .product-cta { padding:.75rem 1.1rem; display:inline-flex; border-radius:.65rem; background:#cbf4e3; color:var(--product-deep); text-decoration:none; }
.cms-product .product-footer { border-top:1px solid var(--product-line); padding:1.4rem 0; color:#45645c; font-size:.9rem; }
.cms-product .nav-footer { display:none; }
@media(max-width:880px) {
  .cms-product .landing-hero:has(.landing-hero-media), .cms-product .product-media-card { grid-template-columns:minmax(0,1fr); }
}
@media(max-width:620px) {
  .cms-product .landing-navigation > div { width:100%; gap:.2rem .7rem; font-size:.86rem; }
  .cms-product .landing-hero { padding:1.15rem; gap:1rem; }
  .cms-product .landing-hero-copy p { line-height:1.55; }
  .cms-product .landing-hero-copy p a { font-size:.86rem; margin-inline-end:.1rem; }
  .cms-product #funciones .landing-card-grid, .cms-product .product-demo .landing-card-grid,
  .cms-product #flujo .landing-card-grid { grid-template-columns:minmax(0,1fr); }
}
"""
