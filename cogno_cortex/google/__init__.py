"""A company's Google account, read for one person of it at a time. READ-ONLY.

One company connects one account. These modules read it for the people of that company, each as far as the
company says, and for nobody else. The roles, the numbers, the scopes, the sentences and the connection are
the host's and come in as arguments; what is fixed here is the direction of a doubt, which is a file, a course
or a calendar that is NOT read.

* :mod:`~cogno_cortex.google.workspace`: the tool ``google_workspace``, over Classroom and Calendar.
* :mod:`~cogno_cortex.google.access`: what one person of one company may read, and how an answer is written.
* :mod:`~cogno_cortex.google.classroom`: courses, students, grades and announcements.
* :mod:`~cogno_cortex.google.calendar`: calendars, an agenda, and the time zone it is told in.
* :mod:`~cogno_cortex.google.people`: which teacher, and which calendar, a person of the team is.
* :mod:`~cogno_cortex.google.names`: finding a thing by name, with the caller's rule.
* :mod:`~cogno_cortex.google.drive`: a file of the Drive as the source of a document, for a panel.
* :mod:`~cogno_cortex.google.report`: the tool ``export_report``, a PDF that somebody asked for.
* :mod:`~cogno_cortex.google.api`: the requests: scopes, refusals, limits and the connection.
* :mod:`~cogno_cortex.google.texts`: the tables of texts, which the host fills.

Import the module you need: this one imports none of them, because most need the extra ``web``.
"""
