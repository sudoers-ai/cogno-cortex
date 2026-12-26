"""A business's documents: who owns one, who reads it, and what a turn may do with it.

``cogno_engram`` stores and searches documents for an opaque owner and an opaque reader. This package is
the layer above: a company, the personas that use its documents, the people and the group chats that read
them. It decides nothing by itself. The roles, the numbers and the sentences are the host's and come in as
arguments; what is fixed here is the direction of a doubt, which is a document that is NOT read.

* :mod:`~cogno_cortex.documents.readers`: the readers, the owner keys and the labels. Every other module
  asks here who may read what.
* :mod:`~cogno_cortex.documents.view`: a document store where each persona sees its part of the company's.
* :mod:`~cogno_cortex.documents.company`: the rules for marking a document for personas, readers and rooms.
* :mod:`~cogno_cortex.documents.turn`: one turn's ``consult_documents`` for one reader, and its records.
* :mod:`~cogno_cortex.documents.did_you_mean`: the question after a search that found nothing, with names the
  asker may read, and the answer to it.
* :mod:`~cogno_cortex.documents.team`: four tools to arrange the documents in a conversation.
* :mod:`~cogno_cortex.documents.intake`: the door of a new file: type, title, PDF reader, pace.
* :mod:`~cogno_cortex.documents.shadow`: a second path for ``knowledge_search``, measured beside the first.

Import the module you need: this one imports none of them, because they need the extra ``documents``.
"""
