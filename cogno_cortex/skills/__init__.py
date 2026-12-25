"""Generic, business-free skills that ship WITH the framework — each behind its own extra.

cortex is the framework, not the product's skills: what a persona can do for a business is the
host's catalog. What lives here is the rare skill that is pure MECHANISM — it knows no tenant, no
persona, no plan and no price, and takes everything that would be business as an injected
parameter. The rule a skill must satisfy to live here: every value that decides WHO may read
WHAT arrives from the caller, never from a default of this library and never from an argument
the model can fill.

Nothing in this package is imported by ``cogno_cortex/__init__``: ``import cogno_cortex`` must
keep working with none of these extras installed, and a test holds it (the import of a module
here is the moment its extra becomes a requirement).

* :mod:`cogno_cortex.skills.consult_documents` — search a ``cogno_engram.DocumentStore``
  (extra ``documents``).
* :mod:`cogno_cortex.skills.web_search` — search the public web through a ``SearchProvider`` the
  host injects (no extra: the provider, its key and its allowance are the host's).
* :mod:`cogno_cortex.skills.web_search_provider` — no skill: a ready ``SearchProvider`` (Brave),
  with the daily allowance in front of it and the probe of its key (extra ``web``).
* :mod:`cogno_cortex.skills.web_fetch` — download ONE public page, behind the SSRF and
  personal-data guards, and return its main text (extra ``web``).
* :mod:`cogno_cortex.skills.search_history` — search what THIS contact said before, through a
  ``HistorySearcher`` the host injects (no extra).
* :mod:`cogno_cortex.skills.knowledge_search` — look up the relations the business has recorded,
  through a ``KnowledgeLookup`` the host injects, read as the reader the host names (no extra).
* :mod:`cogno_cortex.skills.doc_catalog` — no skill: a closed catalog of markdown topics from a
  folder the host gives, and the port that ranks them for a question (no extra).
* :mod:`cogno_cortex.skills.pdf_docs` — no skill: a statement of amounts and an agenda as PDF
  bytes, for a report tool of the host's (extra ``pdf``).
"""
