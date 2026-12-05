"""Composición del portafolio generado y acceso al blog."""

PROFESSIONAL_STYLE = """
.personal-landing #quarto-content { display:block; }
.personal-landing main.content { width:min(calc(100% - 2rem), 1240px); padding-inline:0; margin-inline:auto; }
.personal-landing footer.footer { display:none; }
.personal-landing .portfolio-footer { border-top:1px solid #c6d8e5; padding:1.4rem 0; color:#496074; font-size:.9rem; }
.personal-landing #blog { border:1px solid #bcd3e5; border-radius:1rem; background:#eff6fc; padding:clamp(1.1rem,4vw,3rem); margin-block:1.5rem; }
.personal-landing #blog h2 { font-size:clamp(1.8rem,4vw,3rem); letter-spacing:-.04em; }
.personal-landing #blog > p { margin:1rem 0 1.8rem; }
.personal-landing #blog > p a { display:inline-flex; align-items:center; min-height:44px; padding:.55rem 1rem; border-radius:.5rem; background:#163e68; color:white; text-decoration:none; }
.personal-landing .landing-hero-media figcaption { display:none; }
.personal-landing #perfil .landing-card-grid { grid-template-columns:repeat(auto-fit,minmax(min(100%,17rem),1fr)); }
.personal-landing #proyectos .landing-card-grid { grid-template-columns:repeat(2,minmax(0,1fr)); align-items:stretch; gap:1.25rem; }
.personal-landing .project-card { padding:0; display:grid; grid-template-rows:auto 1fr; overflow:hidden; }
.personal-landing .project-visual { aspect-ratio:16/9; background:#eaf1f7; display:grid; align-items:center; }
.personal-landing .project-visual :is(p,figure,.quarto-figure) { margin:0; }
.personal-landing .project-visual figcaption { display:none; }
.personal-landing .project-visual img { width:100%; aspect-ratio:16/9; object-fit:contain; border-radius:0; }
.personal-landing .project-copy { padding:clamp(1rem,3vw,1.5rem); display:flex; flex-direction:column; gap:.55rem; }
.personal-landing .project-copy :is(h3,p) { margin:0; }
.personal-landing .project-copy p:last-child { margin-top:auto; padding-top:.35rem; }
.personal-landing #herramientas strong { display:inline-block; background:#edf5fb; border:1px solid #bcd3e5; border-radius:.45rem; padding:.3rem .55rem; margin:.15rem; }
@media(max-width:680px) {
    .personal-landing #proyectos .landing-card-grid { grid-template-columns:minmax(0,1fr); }
}
"""

BLOG_STYLE = """
#quarto-header .navbar-title { letter-spacing:.09em; font-size:1.05rem; }
#quarto-header .navbar-title::after { content:"ITIID"; font-size:.65rem; letter-spacing:.17em; }
#quarto-header .navbar-nav.ms-auto a { font-size:.86rem; }
body.about-profile .about-main h1 { letter-spacing:-.04em; }
body.about-profile .about-layout { align-items:start; }
.nav-footer { border-top:1px solid #c6d8e5; }
.historical-cover { margin:clamp(1rem,3vw,2rem) 0; }
.historical-cover img { display:block; width:100%; max-height:clamp(12rem,40vw,24rem); object-fit:contain; border-radius:.8rem; background:#eaf1f7; }
.historical-cover figcaption { color:#496074; font-size:.78rem; margin-top:.55rem; }
.publication-top, .publication-bottom { max-width:56rem; width:100%; margin-inline:auto; }
.publication-top { margin-bottom:clamp(.75rem,2vw,1.5rem); }
.publication-top a, .publication-catalog-link {
    display:inline-flex; align-items:center; gap:.55rem; min-height:44px; color:#17466e; font-weight:650;
    text-underline-offset:.2em;
}
.publication-bottom { margin-top:clamp(2rem,5vw,4rem); padding-top:1.25rem; border-top:1px solid #c9dae7; }
.publication-bottom h2 { margin:0 0 .9rem; color:#082b4c; }
.publication-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:1rem; margin-bottom:.55rem; }
.publication-card {
    display:grid; grid-template-rows:auto 1fr; min-width:0; overflow:hidden; color:#082b4c;
    border:1px solid #c9dae7; border-radius:.75rem; background:#fff; text-decoration:none;
}
.publication-card:hover { border-color:#32658a; }
.publication-card:hover .publication-title { text-decoration:underline; }
.publication-top a:focus-visible, .publication-bottom a:focus-visible {
    outline:3px solid #176395; outline-offset:3px; border-radius:.35rem;
}
.publication-thumb { display:block; aspect-ratio:16/9; overflow:hidden; background:#eaf2f9; }
.publication-thumb img, .publication-thumb-placeholder { display:block; width:100%; height:100%; object-fit:cover; }
.publication-thumb-placeholder { background:linear-gradient(146deg,#dceaf5,#bcd8e9); }
.publication-card-body { display:grid; align-content:start; gap:.35rem; padding:.85rem 1rem 1rem; }
.publication-direction, .publication-category { color:#345573; font-size:.875rem; }
.publication-direction { font-weight:650; }
.publication-title { font-weight:750; line-height:1.35; overflow-wrap:anywhere; }
.publication-card:only-child { grid-column:1/-1; grid-template-columns:minmax(0,12rem) minmax(0,1fr); grid-template-rows:1fr; }
@media (max-width:575px) { .publication-grid { grid-template-columns:minmax(0,1fr); } }
@media (max-width:420px) { .publication-card:only-child { grid-template-columns:minmax(0,1fr); grid-template-rows:auto 1fr; } }
"""
