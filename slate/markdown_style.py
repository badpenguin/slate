"""Editable CSS embedded in rendered Markdown documents."""

# 2026-11-11: mantenere il CSS in un modulo installato con il codice permette
# di editarlo facilmente senza aggiungere risorse o accessi esterni al renderer.
MARKDOWN_CSS = """
body {
    font: 16px/1.55 sans-serif;
    max-width: 980px;
    margin: auto;
    padding: 24px;
}

h2 ~ h2 {
    margin-top: 32px;
    border-top: 1px solid #ddd;
    padding-top: 16px;
}

h3 {
    padding-bottom: 4px;
    text-decoration: underline;
    text-decoration-color: #ddd;
    text-decoration-thickness: 2px;
    text-underline-offset: 4px;
    margin-top: 16px;
    margin-bottom: 0;
}

 h3 + p { 
 	margin-top: 4px; 
}

pre, code {
    font-family: "DejaVu Sans Mono", monospace;
}

pre {
    overflow: auto;
    background: #fafafa;
    padding: 8px;
    margin: 8px 0;
}

img {
    display: block;
    max-width: 100%;
    height: auto;
}

table {
    border-collapse: collapse;
}

td, th {
    border: 1px solid #aaa;
    padding: 6px;
}

/* 2026-11-11: gli stili accessori della preview appartengono al foglio
   condiviso, senza duplicare le regole per titoli e blocchi di codice. */
body > ul, body > ol {
    padding-left: 1.4em;
}

li {
    margin-bottom: 0.5rem;
}

blockquote {
    margin-left: 0;
    padding-left: 16px;
    border-left: 4px solid #d0d7de;
    color: #57606a;
}

.task-list {
    padding-left: 0;
}

.task-list-item {
    list-style: none;
    position: relative;
    padding-left: 1.45em;
}

.task-list-item input {
    position: absolute;
    left: 0;
    top: 0.4em;
    margin: 0;
    accent-color: #1f883d;
}

a {
    color: #0969da;
}

.blocked-image {
    color: #6e7781;
    font-style: italic;
}
"""
