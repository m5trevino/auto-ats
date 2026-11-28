
cvbooster.nnitiwe.io
How ATS Algorithms Actually Read Your Resume: A Developer's Guide to Parsing
CVBooster Team
6–8 minutes

Quick answer

An ATS parses your resume into structured data fields before any human sees it. Clean, semantic formatting – consistent headings, standard section names, and a single-column reading order – lets the parser extract your skills and experience accurately. LaTeX-generated PDFs parse more reliably than Canva or heavily designed templates.
You write clean, modular code for your applications. Why are you sending "spaghetti resume" to recruiters?

To the average job seeker, an Applicant Tracking System (ATS) is a black box that rejects applications. To a software engineer, it should be understood as something far simpler: a Parser.

When you upload a PDF, the ATS doesn't "read" it like a human. It acts as an ingestion pipeline, stripping away the UI (your design) to extract the JSON payload (your skills and experience). If your resume's "frontend" (formatting) breaks the parser's ability to extract the data, you get a null result.

This guide explains the technical reality of resume parsing and why shifting from "Creative Design" to "Structured Data" (like LaTeX) is the only way to guarantee your signal gets through.
The Parsing Pipeline: How It Works

Modern ATS platforms (like Greenhouse, Lever, or Workday) typically follow a three-step process when absorbing a resume:

    Text Extraction (OCR/Layer Reading): The system converts your PDF binary into raw text strings.
    Tokenization & Segmentation: It identifies boundaries–splitting contact info, experience, and education into distinct blocks.
    Entity Recognition (NER): It maps tokens to database fields (e.g., "Python" → SKILL_ID_402, "Senior Engineer" → JOB_TITLE).

If you use complex visual templates, you introduce noise into Step 1. If the text extraction fails, Steps 2 and 3 never happen.
The "Fancy Template" Bug: Why Canva Fails

Many designers and junior devs create resumes in tools like Photoshop, Canva, or Figma. While these look great to the human eye, they are often disastrous for machines.
The Double-Column Parsing Error

Parsers often read specifically left-to-right, top-to-bottom. If you have a two-column layout where your "Contact Info" is on the left and "Summary" is on the right, a basic parser might merge the lines across the columns.

Parsing Failure Example

Expected:
> Name: Alex > Role: Dev
Actual Output:
> Name: Role: Alex Dev

This "garbled data" results in a low match score, not because you lack skills, but because your formatting corrupted the payload.
Why LaTeX is the Superior Choice

If standard word processors are "WYSIWYG" (What You See Is What You Get), LaTeX is "WYSIWYM" (What You See Is What You Mean). It is a document preparation system used universally in academia and science for a reason: Structure.
1. Separation of Content and Presentation

In LaTeX, you define the structure of the data (e.g., \section{Experience}). When compiled to PDF, this structure is embedded in the file's metadata tags. ATS parsers love this because the hierarchy is explicit.
2. Clean Text Layers

LaTeX-generated PDFs usually have perfectly clean underlying text layers. There are no hidden divs or floating text boxes that confuse the OCR. The logic is linear.
3. High Information Density

LaTeX templates (like the ones we engineered for CVBooster) allow for high information density without looking cluttered.
Conclusion: Treat Your CV as Documentation

You wouldn't ship code without documentation. Your resume is essentially the documentation of your career API. Don't obscure it with bad UI. Stick to clean, single-column layouts or LaTeX-based structures that ensure 100% data transmission.
Frequently Asked Questions
Why does my fancy Canva resume fail in ATS? ▼

Is LaTeX better than Word for resumes? ▼

How do I know if my resume is ATS-readable? ▼


academia.stackexchange.com
Do Applicant Tracking Systems (ATS) struggle with LaTeX generated resumes?
5–6 minutes

This question shows research effort; it is useful and clear

7

This question does not show any research effort; it is unclear or not useful

Save this question.

Show activity on this post.

So I have started putting my (LaTeX generated, classic thesis .cls file) resume out there in job applications and this one question has been bugging me. Are Applicant Tracking Systems (ATS) able to read LaTeX generated resumes well? This question is inspired by this post on reddit.

From my understanding, ATS systems can be used to auto detect keywords in resumes that determine if the applicant makes it to later stages in the hiring process. However, when I upload my resume, the auto-complete feature (where the company's system extracts text from my resume to autofill the application) always does a terrible job of extracting the information. It makes me wonder if these systems have a hard time reading LaTeX generated resumes. Does anyone have experience with this?

asked Feb 21, 2023 at 20:49

Aaron Hendrickson's user avatar

8

This answer is useful

3

This answer is not useful

Save this answer.

Loading when this answer was accepted…

Show activity on this post.

I think this might be a serious problem. Many students in STEM use latex and want to get a non-academic job.

Two issues I can think of are non-standard font encoding and the use of glyphs to get proper ligatures. My guess is \usepackage[T1]{fontenc} fixes the first and \input{glyphtounicode} fixes the second.

The safe thing is to bite the bullet and submit a Word document. To fit in. A sad state of affairs.

answered Feb 22, 2023 at 21:59

Terry Loring's user avatar

This answer is useful

1

This answer is not useful

Save this answer.

Loading when this answer was accepted…

Show activity on this post.

If an ATS software tries to parse your application the process can be roughly separated into two steps.

First it needs to extract the raw text from your pdf file. Depending on whether your pdf file was generated by Acrobate Writer, MS Word, LaTeX or some other method the internal structure of the pdf might be somewhat different but any not completely terrible pdf reader will get the text out of the pdf no matter how the pdf was generated.

Second it needs to transform the raw text into useful information and 'understand' it. This is hard for a software and the formatting of the document (a table, running text, different text boxes) can make this more or less difficult, depending on the specific software. Any ATS software might fail on your CV here but that has nothing to do with the fact that you used LaTeX but rather that they tried to use software for a task that was to difficult for their software. If that happens making the same CV with MS word or some other software won't change anything, but changing the formatting might.

answered Feb 22, 2023 at 12:23

quarague's user avatar

5
You must log in to answer this question.

Start asking to get answers

Find the answer to your question by asking.

Ask question

Explore related questions

See similar questions with these tags.




atsverification.com
Are LaTeX Resumes ATS-Friendly? The Two Traps and the Fix
Syed Muhammad Tanzeel Hayder
6–8 minutes

An engineer asked me this in a thread this morning and I realised nobody answers it properly: I run a resume parser, pdfTeX files come through it regularly, and the honest answer is that LaTeX resumes parse better than the average Word export, with two traps that are invisible on screen and catch exactly the people who care most about getting it right. Here is what I see, why it happens, and the three lines of preamble that fix it.

Key takeaways

    LaTeX PDFs have a real text layer, embedded fonts and, in most templates, a single column. That is three of the four things that matter, so they land in the clean group more often than not.
    Trap 1, ligatures: pdfTeX merges "fi", "fl", "ff" into single glyphs. Some extractors return them as one special character, so "Financial" no longer contains the string "fi" and a keyword search for "financial" misses it.
    Trap 2, icon fonts: the FontAwesome envelope and phone symbols in the contact line extract as garbage characters, the same failure as icon bullets in Word.
    The fix is a few preamble lines plus the right template choice. Then one terminal command tells you exactly what a parser will receive.
    Two-column LaTeX templates scramble exactly like two-column Word files. AltaCV, Deedy and their cousins look superb and read in the wrong order.

Why LaTeX starts ahead

A parser does not see your resume. It extracts the text layer of the file and fills a database from it, in whatever order the file hands the text over. Most of the damage I see in the live data comes from layout decisions: skills in tables, text in headers, two columns, decorative bullets, fonts that never got embedded. LaTeX avoids several of those by default. The text layer is real, fonts are embedded, and the templates engineers reach for first, Jake's resume, moderncv, the plain article class with a few custom commands, are single-column documents with ordinary section headings. I see those files come through and parse close to perfectly.

So if you already have a one-column LaTeX resume, you are most of the way there. The remaining problems are the ones you cannot see by looking at the PDF.
Trap 1: ligatures

TeX typesets "fi", "fl", "ff", "ffi" and "ffl" as single ligature glyphs because that is what fine typography does. The problem is downstream: when a parser extracts that text, it depends on the PDF carrying a proper mapping from glyph back to characters. With some pdfTeX font setups that mapping is incomplete, and the extractor returns the ligature as one special character rather than two letters. On screen "Financial" looks perfect. In the database it may be stored as F-ﬁ-n-a-n-c-i-a-l, and a recruiter's search for "financial" returns nothing, because the string "fi" is not in it. The same goes for "efficient", "profile", "workflow", "staff", "office" and every other word in your vocabulary that happens to contain one of those pairs.

Three ways to fix it, pick by engine:

    pdflatex: load \usepackage[T1]{fontenc}, \usepackage{lmodern} and \usepackage{cmap}. The cmap package writes a ToUnicode map into the PDF so ligature glyphs extract as their letters. T1 encoding also fixes accented characters, which in the old OT1 default extract as a base letter plus a floating accent.
    Belt and braces on pdflatex: \usepackage{microtype} then \DisableLigatures{encoding = *, family = *}. No ligatures are typeset at all, so there is nothing to mis-extract. The microtype documentation covers the option.
    XeLaTeX or LuaLaTeX with fontspec: \setmainfont{YourFont}[Ligatures=NoCommon]. Same outcome, one option.

A resume is not a novel. Nobody on an admissions committee or a hiring panel will notice the absence of an "fi" ligature. A keyword filter will absolutely notice its presence.
Trap 2: icon fonts in the contact line

Templates love a small envelope before the email address and a phone glyph before the number, usually from FontAwesome via \faEnvelope and friends. To a human that reads as polished. To a parser the icon is a character from a symbol font with no meaningful Unicode mapping, so it extracts as a stray glyph glued to your email address. In the worst case the parser's contact detection, which is looking for a clean email pattern, fails on the line entirely. This is the LaTeX version of the icon-bullets failure that affects 18 percent of the resumes I see. Fix: drop the icons and write the labels, or just the values. "Email: you@example.com" parses. A tiny envelope does not.
The template decision that matters more than both

Everything above is a preamble fix. The template choice is structural. The beautiful two-column LaTeX resumes, AltaCV, Deedy, the Awesome-CV sidebar variants, produce PDFs whose text layer is read top to bottom, one column at a time. The sidebar's skills land in the middle of your work history, dates detach from their jobs, and the result is the two-column scramble I wrote about in are two-column resumes ATS-friendly. LaTeX does not rescue you from that; it just renders the scramble in Computer Modern. Pick a single-column template, keep the headings boring, and use the full width.

Two smaller points from the same family: put dates on the same line as the job title, right-aligned with a tab stop rather than in a separate column (the date format guide has the safe patterns), and keep section headings as plain text, not small caps in a custom font, so the parser can classify them.
The one-line check

You compiled it, so you have a terminal. Run:

pdftotext resume.pdf - | head -40

That prints roughly the text layer a parser receives. Read the first screen. If your name is on the first line, the contact line is clean, the first job title has its dates next to it, and "Financial" comes out as F-i-n-a-n-c-i-a-l, you are done. If you want the strict version, with the failures named and the extracted text shown next to your original, the free scan does the same thing in the browser with no signup. Either way you are checking the layer that matters, which is the one the PDF viewer never shows you. (The copy-paste version of the same test, for people without a terminal, is in the copy-paste ATS test.)
Where engineers actually lose

Not in the parse, usually. The files I see from LaTeX users are structurally fine far more often than the Canva ones. Where they lose is the content underneath: bullets that list technologies without outcomes, and the assumption that a clean compile means a strong resume. The parse check above takes a minute. The harder work is the part covered in ATS resumes for software engineers, and no package fixes that.




resumeoptimizerpro.com
LaTeX Resume Template: Best Options, ATS Risks, and When to Use One | Resume Optimizer Pro
Resume Optimizer Pro Editorial Team
31–40 minutes

A LaTeX resume from a well-chosen template tells a hiring manager something before they read a single word: this person knows their tools. For software engineers, quantitative researchers, and academics, that signal matters. What most LaTeX resume guides miss is that the template choice also determines whether your resume parses cleanly in the ATS standing between you and that hiring manager.
Why Developers and Academics Use LaTeX Resumes
Typography precision

LaTeX produces professionally typeset output that standard word processors cannot match. Character spacing, line height, hyphenation, and font rendering are handled by a typesetting engine rather than a WYSIWYG interface. The result is a document that looks like it came from a print production environment, not a consumer software tool.
Version control compatibility

LaTeX source files are plain text. This means you can track every change to your resume in Git, diff versions, branch for different job types, and maintain a clean history. For engineers who already live in terminal-and-editor workflows, this is a natural fit. Resume.docx in Dropbox is not.
Industry signaling

In software engineering, data science, quantitative finance, and academic research, a LaTeX resume is a soft signal that the candidate is technically competent and pays attention to detail. Hiring managers at tech companies and research institutions recognize the format. Jake's Resume became a de facto community standard in these circles.
Consistency across machines

A LaTeX-compiled PDF renders identically on every device. There are no font-substitution issues, no spacing shifts when opened in a different version of Word, no layout changes between Windows and Mac. For a document you are sending to dozens of employers, rendering consistency matters.
The ATS Compatibility Reality

LaTeX itself is not the ATS problem. Layout choices are. Here is what passes and what fails:
What passes ATS

    Single-column layouts compiled with pdflatex: Text flows in a single logical column, ATS reads it top-to-bottom, content is extracted correctly.
    Standard PDF text encoding: pdflatex embeds fonts in a way that makes text copy-pasteable from the PDF. If you can select and copy your name and work history from the PDF viewer, the ATS text extraction will work.
    Standard section headers: "Experience," "Education," "Skills" are universally recognized by ATS parsers. Custom headers like "Where I Have Worked" or "Things I Know" confuse some systems.

What fails ATS

    XeLaTeX and LuaLaTeX: These compilers are preferred for custom font loading and multilingual support, but they produce PDF output that some ATS parsers cannot extract text from reliably. Use pdflatex for job applications unless you have a specific reason to use XeLaTeX.
    Multi-column layouts: A two-column resume presents contact information or skills on the left and work history on the right. ATS systems typically read PDF text in the order it appears in the file, which for two-column layouts is often horizontally across the full width rather than within each column. The result is garbled output where "Python" and "2019-2022" appear mid-sentence in extracted work history.
    Custom fonts loaded as images: Some decorative templates embed font glyphs as vector images rather than text characters. These produce beautiful printed output but are completely invisible to text extraction.
    Graphics, tables, and text boxes: Content inside LaTeX table environments or TikZ graphics is often not extracted at all. Contact information placed in a header graphic is particularly dangerous: the ATS may have no way to identify your name or email.
    Unusual Unicode symbols: Decorative bullets, custom section separators using Unicode characters, and special glyphs may not be recognized by ATS character sets.

The copy-paste test: Open your compiled PDF in any PDF viewer, select all text (Ctrl+A), and paste into a plain text editor. If the result is garbled, scrambled, or missing sections, your ATS text extraction will have the same problems. Fix the layout before submitting.

See what an ATS actually reads on your resume

Upload your resume and see the exact text a parser pulls out, line by line. We fix the formatting automatically.

Optimize My Resume →
The Best LaTeX Resume Templates Compared
Template    Best For    Style   ATS Risk    GitHub Stars / Usage
Jake's Resume   Software engineers, CS students     Minimal, single-column  Very low    Community standard in software engineering
Awesome-CV  Polished professional look  Modern, colored header  Low (if pdflatex)   Widely forked; Overleaf gallery
Moderncv    Academic and research roles     Clean, multiple theme options   Low to moderate (classic theme)     Long-established; CTAN package
Deedy CV    Design-forward two-page CVs     Two-column, dense   Higher (two-column layout)  Popular in CS academic circles
SWE Resume Template     Software engineers, new grads   Single-column, structured   Very low    Specifically built for ATS safety
Jake's Resume (deep dive)

Jake's Resume is the closest thing to a community standard for software engineering resumes. It is a single-column, minimal template that has been widely adopted across the industry. The reason for its dominance is not just aesthetics: it is genuinely ATS-safe by design.

The template uses pdflatex-compatible fonts, a clean single-column layout, standard section headers, and no graphical elements. Contact information is in plain text at the top. Every element is extractable by ATS parsers.

Here is the core structure of Jake's Resume so you can understand what makes it work:

\documentclass[letterpaper,11pt]{article}
\usepackage{latexsym}
\usepackage[empty]{fullpage}
\usepackage{titlesec}
\usepackage{marvosym}
\usepackage[usenames,dvipsnames]{color}
\usepackage{verbatim}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\usepackage{fancyhdr}
\usepackage[english]{babel}
\usepackage{tabularx}

\begin{document}

%----------HEADING----------
\begin{center}
    {\Huge \scshape Your Name} \\ \vspace{1pt}
    City, State $|$ \small \href{mailto:you@email.com}{you@email.com} $|$
    \href{https://linkedin.com/in/yourprofile}{linkedin.com/in/yourprofile} $|$
    \href{https://github.com/yourusername}{github.com/yourusername}
\end{center}

%-----------EDUCATION-----------
\section{Education}
  \resumeSubHeadingListStart
    \resumeSubheading
      {University Name}{City, State}
      {Bachelor of Science in Computer Science}{Aug. 2018 -- May 2022}
  \resumeSubHeadingListEnd

%-----------EXPERIENCE-----------
\section{Experience}
  \resumeSubHeadingListStart
    \resumeSubheading
      {Company Name}{Month Year -- Month Year}
      {Job Title}{City, State}
      \resumeItemListStart
        \resumeItem{Accomplishment one with quantified impact}
        \resumeItem{Accomplishment two using relevant keywords}
      \resumeItemListEnd
  \resumeSubHeadingListEnd

%-----------SKILLS-----------
\section{Technical Skills}
 \begin{itemize}[leftmargin=0.15in, label={}]
    \small{\item{
     \textbf{Languages}{: Python, Java, C++, JavaScript} \\
     \textbf{Frameworks}{: React, Node.js, Django, FastAPI} \\
     \textbf{Tools}{: Git, Docker, Kubernetes, AWS}
    }}
 \end{itemize}

\end{document}

Key observations: no graphics, no two-column layout, no custom fonts, contact information in plain text at the top, technical skills in a plain text list. Every element passes the copy-paste test.
Awesome-CV

Awesome-CV produces a polished, visually distinctive resume with a colored header bar and clean section dividers. It is widely available on Overleaf and popular in professional circles. The ATS risk is low when compiled with pdflatex and when the header color is implemented as LaTeX color rather than an image. Verify with the copy-paste test before submitting to ATS-heavy portals.
Moderncv

Moderncv is an established LaTeX package (available via CTAN) with several themes: classic, banking, casual, and oldstyle. The classic and banking themes are single-column and ATS-safe. The package is widely used in academic circles, where CV formatting conventions differ from industry resumes. For PhD applications, research roles, and academic job markets, Moderncv's structured format is appropriate.
Deedy CV

Deedy CV is visually distinctive and popular in computer science PhD programs. Its two-column layout, however, is a known ATS parsing risk. If you use Deedy CV for industry applications, test your output with the copy-paste method before submitting. For academic applications where the document goes directly to a faculty committee rather than through an ATS portal, this risk is less relevant.
The Three Edits That Fix Almost Any LaTeX Template

Community LaTeX templates are optimized for how they look, not for how they parse, and the authors were right to do that: most were written before parser screening was the default and were shared as typography, not as job-search infrastructure. The good news is that the failure modes repeat. Across the popular templates, three edits resolve the overwhelming majority of parsing problems, and none of them requires understanding the template's internals.
Edit 1: Delete the icon package

Templates that show a little phone or envelope beside your contact details are loading FontAwesome or a similar glyph package. Those glyphs occupy the same position as text but frequently extract as replacement characters or as nothing, which can take your phone number and email out with them. Look near the top of the file for a line resembling one of these:

\usepackage{fontawesome}      % or fontawesome5, academicons, etc.

% ...then further down, in the contact line:
\faPhone\ (512) 555-0142 \quad \faEnvelope\ jordan.avery@email.com

Remove the \usepackage line, then delete each \fa... command where it appears, leaving the text beside it intact. The result reads as plain characters and loses nothing a reader needs.
Edit 2: Collapse any side-by-side construction

This is the edit that matters most, because reading order damage is the failure that destroys meaning rather than just dropping a field. Search the file for minipage, multicol, tabular, and paracol. A tabular holding a genuine data table is fine. A tabular or minipage pair that positions your skills beside your experience is the problem:

% BEFORE: two streams, extracted in an unpredictable order
\begin{minipage}[t]{0.62\textwidth}
  \section{Experience} ...
\end{minipage}
\hfill
\begin{minipage}[t]{0.34\textwidth}
  \section{Skills} ...
\end{minipage}

% AFTER: one stream, unambiguous order
\section{Experience}
...
\section{Skills}
...

You lose the sidebar look and gain a document whose sections arrive in the sequence you intended. If the template used the sidebar to keep the resume to one page, recover the space by tightening margins with geometry rather than by restoring the columns.
Edit 3: Rename invented section headings

Designer-oriented templates like renaming sections. "Odyssey" for work history and "Arsenal" for skills look distinctive and leave the content underneath unlabeled, because classification looks for the conventional words. Change them back to Experience, Education, Skills, Projects. This is a pure find-and-replace and it costs you nothing that a hiring decision depends on.

One caveat on dates. Several templates place the date in a right-hand table cell, which detaches it from its role during parsing and can attach it to the wrong entry. Setting dates inline with \hfill on the same line as the job title avoids the problem entirely and looks identical.
Template    Needs edit 1 (icons)    Needs edit 2 (columns)  Needs edit 3 (headings)     Effort to make safe
Jake's Resume   No  No  No  None, ships safe
Awesome-CV  Yes     No  No  Minutes
Moderncv (classic)  Yes, theme dependent    No  No  Minutes
Moderncv (casual/banking)   Yes     Theme dependent     No  Moderate, prefer classic
Deedy CV    No  Yes, core to the design     Some variants   High, the layout is the template
Friggeri CV     Yes     Yes, graphic sidebar    Yes     Not worth it, start elsewhere

Read the last column as the actual recommendation. When a template needs all three edits, what remains afterwards is no longer that template, and you would have been faster starting from a single-column base. Our Overleaf CV template guide carries a complete minimal document you can paste into a blank project for exactly that case.
How to Use LaTeX Resume Templates on Overleaf

Overleaf is a browser-based LaTeX editor that requires no local installation. The free plan is sufficient for resume building. Here is the step-by-step process:

    Create a free Overleaf account at overleaf.com. No credit card required for the free tier.
    Browse the template gallery at overleaf.com/gallery and filter by "CV." Jake's Resume, Awesome-CV, and Moderncv are all available.
    Click "Open as Template" on your chosen template. Overleaf creates a copy in your account that you can edit directly.
    Edit the .tex source file in the left panel. Replace placeholder text with your actual information. The preview panel on the right updates automatically.
    Verify the compiler setting. In Overleaf, go to Menu (top left) and confirm "Compiler" is set to pdfLaTeX. This is the ATS-safe option.
    Compile and download. Click the green "Recompile" button to generate the PDF. Download via the PDF icon. The file is ready to submit.
    Run the copy-paste test on your downloaded PDF before submitting to any application portal.

Overleaf collaboration tip: The free Overleaf plan supports one collaborator per project. If you want someone else to review or edit your resume source, you can share a link. For a resume this is usually sufficient.
Compile Errors You Will Hit, and What They Actually Mean

The gap between downloading a LaTeX template and having a resume is usually one confusing error message. LaTeX errors are notoriously bad at pointing to the real problem: the line number it reports is where the compiler finally gave up, which is often far from where you broke something. Five errors account for most of what goes wrong on a resume template, and each has a reliable fix.
Error   What it usually means   Fix
Undefined control sequence  You used a command the document does not know, most often because you deleted a \usepackage line that defined it, or the template expects a package Overleaf has not loaded.    Read which command it names. If you removed the package deliberately, remove its commands too rather than restoring it.
Missing $ inserted  An unescaped special character in ordinary text. Almost always a bare %, &, #, or _ in a company name or a metric.  Escape it with a backslash: write \%, \&, \#, \_. This is the single most common resume-specific error, because achievements are full of percent signs.
File ... not found  The template references an asset you do not have, typically a logo, a photo, or a .cls class file that lived in the original repository.    Upload the missing file, or delete the line that includes it. For a resume, a missing logo is usually one you did not want anyway.
\begin{itemize} ended by \end{document}     An unclosed environment. You deleted an \end{itemize} while removing a bullet, so LaTeX ran to the end of the file looking for it.  Find the section you last edited and check every \begin has a matching \end. The reported line number is not where the problem is.
Overfull \hbox  A warning rather than an error, and the document still compiles. Something is too wide for the line, usually a long URL or an unbroken skill list.  Safe to ignore unless you can see text running into the margin. If you can, shorten the line or wrap the URL in \url{}.

The escaping rule deserves emphasis because it bites resume writers specifically. Quantified achievements are exactly where a bare percent sign appears, and LaTeX treats % as the start of a comment. Write "reduced churn by 30%" unescaped and LaTeX silently swallows the rest of that line, so the bullet compiles without error and comes out truncated. That is worse than a crash, because nothing tells you it happened. Always write 30\%.

One workflow habit prevents most of this: recompile after every small edit rather than making ten changes and then building. When the document breaks you will know exactly which change did it, which turns a twenty-minute hunt into a five-second undo.
LaTeX vs Word vs Google Docs: When to Use Each
Situation   Recommended Format  Reason
Software engineering (new grad / internship)    LaTeX (Jake's Resume)   Industry standard; ATS-safe; signals competence
Academic applications (PhD, postdoc, faculty)   LaTeX (Moderncv or Awesome-CV)  Expected format; CV conventions differ from industry
Quantitative finance, data science  LaTeX or Word   Either accepted; LaTeX preferred for research-adjacent roles
Corporate / non-technical roles     Word (.docx) or Google Docs     DOCX parses more reliably across legacy ATS systems
Recruiter submission (staffing agency)  Word (.docx)    Recruiters often edit candidate resumes; .docx is required
Creative / design roles     PDF from InDesign or Canva  Visual presentation outweighs ATS concerns for these roles
Federal government applications     Plain text or USAJobs builder   USAJobs has specific format requirements; LaTeX is overkill
ATS Testing Your LaTeX Resume

Compiling successfully and producing a PDF is not the same as passing ATS. Here is the three-step testing process:
Step 1: The copy-paste test

Open your compiled PDF. Select all text (Ctrl+A / Cmd+A). Paste into a plain text editor. Check: Is your name at the top? Does your work history read in chronological order? Are your skills listed coherently? If the pasted text is scrambled or missing sections, your ATS extraction will fail.
Step 2: Application portal preview

Many ATS portals (Workday, Greenhouse, Lever) show a preview of the parsed resume before you submit. Use this preview to check that your contact information, work history, and skills sections appear as expected. If the portal shows garbled or missing text in the preview, do not submit until you resolve the issue.
Step 3: Job-specific ATS scoring

Even a perfectly parsed LaTeX resume can score poorly against a specific job if it lacks the right keywords, skill terminology, or job title alignment. After confirming your PDF parses cleanly, run it through an ATS checker against the actual job description you are targeting.

Resume Optimizer Pro's free ATS checker scores your resume against the specific job posting using the seven-category model enterprise ATS platforms use: skills, job titles, education, certifications, management level, industries, and languages. This is the step most LaTeX resume guides skip entirely.
Frequently Asked Questions

It depends on the template and how it is exported. Single-column LaTeX resumes compiled with pdflatex and exported as standard PDF are generally parseable by modern ATS. Multi-column layouts, custom fonts loaded as images, and graphics-heavy templates can fail ATS parsing. Always test your exported PDF with an ATS checker before applying.

Jake's Resume is the most widely used LaTeX resume template among software engineers. Awesome-CV is popular for its polished look. Moderncv is preferred in academic circles. All three are available on Overleaf.

For software engineers applying to tech companies, LaTeX (specifically Jake's Resume) is widely accepted and signals technical competence. For non-technical roles or roles using older ATS systems, Word-format resumes are safer. If you use LaTeX, always test the exported PDF for ATS compatibility.

Yes. Overleaf offers a free tier that includes access to all LaTeX resume templates in its gallery. You can compile, edit, and export PDF resumes without installing LaTeX locally. The free plan supports one collaborator per project.

Use pdflatex. It produces PDF output with proper text encoding that ATS systems can extract reliably. XeLaTeX and LuaLaTeX are useful for custom font loading and multilingual documents, but they can produce PDF output that some ATS parsers cannot read correctly. In Overleaf, you can check and change the compiler under Menu.

Open your compiled PDF, select all text (Ctrl+A), and paste into a plain text editor. If the text reads logically from top to bottom with your name, contact info, work history, and skills in order, your ATS extraction will work. Then upload the PDF to Resume Optimizer Pro's free ATS checker with the target job description to see your job-specific match score.

Yes, if you are applying through an online portal. Icon glyphs sit where text should be and frequently extract as replacement characters or as nothing at all, which can take your phone number and email out with them. Losing contact details is the most expensive parsing failure there is, because a strong match nobody can reply to is worth nothing. Delete the \usepackage{fontawesome} line and remove each \fa... command, leaving the text beside it. Your contact line then reads as plain characters and no human reader misses the icons.

Not for portal applications, regardless of how it is built. The risk comes from the compiled PDF's reading order, not from the LaTeX construct that produced it, so minipage, multicol, paracol and a layout tabular all carry the same problem. Extraction flattens the page into one linear stream, and a two-column design gives that stream no reliable sequence: your job titles can interleave with your skills. The content is all technically present, which is what makes this failure so hard to notice. Two-column LaTeX is fine when a human opens the PDF directly, such as an emailed attachment or a conference handout.

Submit the PDF unless the employer explicitly asks for a Word file. A pdflatex-compiled PDF from a single-column template has a clean text layer and parses reliably, and PDF is the default expectation for online applications. Converting LaTeX to DOCX is the worse path: the available converters produce documents full of text boxes and irregular spacing, and text boxes are among the structures parsers handle worst, so you can convert a safe document into an unsafe one. If a Word file is genuinely required, rebuild the content in Word using ordinary headings and paragraphs rather than converting.




cvbooster.nnitiwe.io
How ATS Algorithms Actually Read Your Resume: A Developer's Guide to Parsing
CVBooster Team
6–8 minutes

Quick answer

An ATS parses your resume into structured data fields before any human sees it. Clean, semantic formatting – consistent headings, standard section names, and a single-column reading order – lets the parser extract your skills and experience accurately. LaTeX-generated PDFs parse more reliably than Canva or heavily designed templates.
You write clean, modular code for your applications. Why are you sending "spaghetti resume" to recruiters?

To the average job seeker, an Applicant Tracking System (ATS) is a black box that rejects applications. To a software engineer, it should be understood as something far simpler: a Parser.

When you upload a PDF, the ATS doesn't "read" it like a human. It acts as an ingestion pipeline, stripping away the UI (your design) to extract the JSON payload (your skills and experience). If your resume's "frontend" (formatting) breaks the parser's ability to extract the data, you get a null result.

This guide explains the technical reality of resume parsing and why shifting from "Creative Design" to "Structured Data" (like LaTeX) is the only way to guarantee your signal gets through.
The Parsing Pipeline: How It Works

Modern ATS platforms (like Greenhouse, Lever, or Workday) typically follow a three-step process when absorbing a resume:

    Text Extraction (OCR/Layer Reading): The system converts your PDF binary into raw text strings.
    Tokenization & Segmentation: It identifies boundaries–splitting contact info, experience, and education into distinct blocks.
    Entity Recognition (NER): It maps tokens to database fields (e.g., "Python" → SKILL_ID_402, "Senior Engineer" → JOB_TITLE).

If you use complex visual templates, you introduce noise into Step 1. If the text extraction fails, Steps 2 and 3 never happen.
The "Fancy Template" Bug: Why Canva Fails

Many designers and junior devs create resumes in tools like Photoshop, Canva, or Figma. While these look great to the human eye, they are often disastrous for machines.
The Double-Column Parsing Error

Parsers often read specifically left-to-right, top-to-bottom. If you have a two-column layout where your "Contact Info" is on the left and "Summary" is on the right, a basic parser might merge the lines across the columns.

Parsing Failure Example

Expected:
> Name: Alex > Role: Dev
Actual Output:
> Name: Role: Alex Dev

This "garbled data" results in a low match score, not because you lack skills, but because your formatting corrupted the payload.
Why LaTeX is the Superior Choice

If standard word processors are "WYSIWYG" (What You See Is What You Get), LaTeX is "WYSIWYM" (What You See Is What You Mean). It is a document preparation system used universally in academia and science for a reason: Structure.
1. Separation of Content and Presentation

In LaTeX, you define the structure of the data (e.g., \section{Experience}). When compiled to PDF, this structure is embedded in the file's metadata tags. ATS parsers love this because the hierarchy is explicit.
2. Clean Text Layers

LaTeX-generated PDFs usually have perfectly clean underlying text layers. There are no hidden divs or floating text boxes that confuse the OCR. The logic is linear.
3. High Information Density

LaTeX templates (like the ones we engineered for CVBooster) allow for high information density without looking cluttered.
Conclusion: Treat Your CV as Documentation

You wouldn't ship code without documentation. Your resume is essentially the documentation of your career API. Don't obscure it with bad UI. Stick to clean, single-column layouts or LaTeX-based structures that ensure 100% data transmission.
Frequently Asked Questions
Why does my fancy Canva resume fail in ATS? ▼

Is LaTeX better than Word for resumes? ▼

How do I know if my resume is ATS-readable? ▼


letx.app
How to Make an ATS-Friendly Resume in LaTeX
Shihab Shahriar Antor
3–4 minutes

A tracking system reads your resume as plain text before any person sees it, so what matters is not how the PDF looks but what falls out of its text layer. LaTeX is fine at this: every engine writes a real text layer. What breaks is layout. Two columns, a name drawn inside a graphic, skills in a table grid, and dates in a side rail all survive the eye and fail the parser.
Watch a layout choice break the parse

Turn each choice on and read the right-hand side. That column is not a simulation of a vendor, it is what text extraction yields, which is the first thing any tracking system does with your file.
Check your own file in one command

You do not have to trust an article about this, including this one. Poppler ships pdftotext, and running it against your own resume shows you precisely what a parser receives:

pdftotext -layout resume.pdf - | head -40

Read the output as a stranger would. Is your name the first line? Do the dates sit beside the roles they belong to? Did your skills survive as separate words? Drop the -layout flag and run it again, because some parsers do not preserve layout at all, and that is the harsher and more revealing test.
The rules that actually matter

    One column for anything that must be read. A sidebar for a photo is survivable. A sidebar holding your employment dates is not.
    Real text everywhere, including the header. A name set inside a TikZ banner or an included image extracts as nothing, and the field a recruiter searches by is the one you lost.
    Lists, not grids. A skills grid built from tabular often extracts with no separator at all.
    Standard section names. Experience, Education, Skills, Publications. A section called "Where I have been" is a section nothing matches.
    Dates next to their roles, in one format. Pick "2024 to 2026" or "2024 - 2026" and hold it. Mixed formats within one file are a common cause of missing employment history.

None of this requires an ugly document. Every rule above is about where text sits in the page structure, not about typography, and a single-column resume with good spacing and a real typeface reads better to a human than a crowded two-column one anyway.
Getting there without rewriting it yourself

If you already have a resume with the risky choices in it, the work is mechanical: collapse the columns, pull the header text out of the graphic, turn the grid into a list. That is the kind of edit Lexi is good at, because every step is a rule rather than a judgment. The prompts below are the ones that produce the edit rather than a description of it.
Start from a template that already parses

Easier than repairing one: begin with a single-column layout. The CV and resume templates include plenty of them, and the resume template roundup sorts them by career stage and country, since a German Lebenslauf and a US resume are not the same document. Whichever you pick, run the pdftotext check on the compiled file before you send it anywhere.
Ready to try LetX?

Join researchers and students focusing on their work, not the tools.

Get Started Free



resumeoptimizerpro.com
LaTeX Resume Template: Best Options, ATS Risks, and When to Use One | Resume Optimizer Pro
Resume Optimizer Pro Editorial Team
31–40 minutes

A LaTeX resume from a well-chosen template tells a hiring manager something before they read a single word: this person knows their tools. For software engineers, quantitative researchers, and academics, that signal matters. What most LaTeX resume guides miss is that the template choice also determines whether your resume parses cleanly in the ATS standing between you and that hiring manager.
Why Developers and Academics Use LaTeX Resumes
Typography precision

LaTeX produces professionally typeset output that standard word processors cannot match. Character spacing, line height, hyphenation, and font rendering are handled by a typesetting engine rather than a WYSIWYG interface. The result is a document that looks like it came from a print production environment, not a consumer software tool.
Version control compatibility

LaTeX source files are plain text. This means you can track every change to your resume in Git, diff versions, branch for different job types, and maintain a clean history. For engineers who already live in terminal-and-editor workflows, this is a natural fit. Resume.docx in Dropbox is not.
Industry signaling

In software engineering, data science, quantitative finance, and academic research, a LaTeX resume is a soft signal that the candidate is technically competent and pays attention to detail. Hiring managers at tech companies and research institutions recognize the format. Jake's Resume became a de facto community standard in these circles.
Consistency across machines

A LaTeX-compiled PDF renders identically on every device. There are no font-substitution issues, no spacing shifts when opened in a different version of Word, no layout changes between Windows and Mac. For a document you are sending to dozens of employers, rendering consistency matters.
The ATS Compatibility Reality

LaTeX itself is not the ATS problem. Layout choices are. Here is what passes and what fails:
What passes ATS

    Single-column layouts compiled with pdflatex: Text flows in a single logical column, ATS reads it top-to-bottom, content is extracted correctly.
    Standard PDF text encoding: pdflatex embeds fonts in a way that makes text copy-pasteable from the PDF. If you can select and copy your name and work history from the PDF viewer, the ATS text extraction will work.
    Standard section headers: "Experience," "Education," "Skills" are universally recognized by ATS parsers. Custom headers like "Where I Have Worked" or "Things I Know" confuse some systems.

What fails ATS

    XeLaTeX and LuaLaTeX: These compilers are preferred for custom font loading and multilingual support, but they produce PDF output that some ATS parsers cannot extract text from reliably. Use pdflatex for job applications unless you have a specific reason to use XeLaTeX.
    Multi-column layouts: A two-column resume presents contact information or skills on the left and work history on the right. ATS systems typically read PDF text in the order it appears in the file, which for two-column layouts is often horizontally across the full width rather than within each column. The result is garbled output where "Python" and "2019-2022" appear mid-sentence in extracted work history.
    Custom fonts loaded as images: Some decorative templates embed font glyphs as vector images rather than text characters. These produce beautiful printed output but are completely invisible to text extraction.
    Graphics, tables, and text boxes: Content inside LaTeX table environments or TikZ graphics is often not extracted at all. Contact information placed in a header graphic is particularly dangerous: the ATS may have no way to identify your name or email.
    Unusual Unicode symbols: Decorative bullets, custom section separators using Unicode characters, and special glyphs may not be recognized by ATS character sets.

The copy-paste test: Open your compiled PDF in any PDF viewer, select all text (Ctrl+A), and paste into a plain text editor. If the result is garbled, scrambled, or missing sections, your ATS text extraction will have the same problems. Fix the layout before submitting.

See what an ATS actually reads on your resume

Upload your resume and see the exact text a parser pulls out, line by line. We fix the formatting automatically.

Optimize My Resume →
The Best LaTeX Resume Templates Compared
Template    Best For    Style   ATS Risk    GitHub Stars / Usage
Jake's Resume   Software engineers, CS students     Minimal, single-column  Very low    Community standard in software engineering
Awesome-CV  Polished professional look  Modern, colored header  Low (if pdflatex)   Widely forked; Overleaf gallery
Moderncv    Academic and research roles     Clean, multiple theme options   Low to moderate (classic theme)     Long-established; CTAN package
Deedy CV    Design-forward two-page CVs     Two-column, dense   Higher (two-column layout)  Popular in CS academic circles
SWE Resume Template     Software engineers, new grads   Single-column, structured   Very low    Specifically built for ATS safety
Jake's Resume (deep dive)

Jake's Resume is the closest thing to a community standard for software engineering resumes. It is a single-column, minimal template that has been widely adopted across the industry. The reason for its dominance is not just aesthetics: it is genuinely ATS-safe by design.

The template uses pdflatex-compatible fonts, a clean single-column layout, standard section headers, and no graphical elements. Contact information is in plain text at the top. Every element is extractable by ATS parsers.

Here is the core structure of Jake's Resume so you can understand what makes it work:

\documentclass[letterpaper,11pt]{article}
\usepackage{latexsym}
\usepackage[empty]{fullpage}
\usepackage{titlesec}
\usepackage{marvosym}
\usepackage[usenames,dvipsnames]{color}
\usepackage{verbatim}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\usepackage{fancyhdr}
\usepackage[english]{babel}
\usepackage{tabularx}

\begin{document}

%----------HEADING----------
\begin{center}
    {\Huge \scshape Your Name} \\ \vspace{1pt}
    City, State $|$ \small \href{mailto:you@email.com}{you@email.com} $|$
    \href{https://linkedin.com/in/yourprofile}{linkedin.com/in/yourprofile} $|$
    \href{https://github.com/yourusername}{github.com/yourusername}
\end{center}

%-----------EDUCATION-----------
\section{Education}
  \resumeSubHeadingListStart
    \resumeSubheading
      {University Name}{City, State}
      {Bachelor of Science in Computer Science}{Aug. 2018 -- May 2022}
  \resumeSubHeadingListEnd

%-----------EXPERIENCE-----------
\section{Experience}
  \resumeSubHeadingListStart
    \resumeSubheading
      {Company Name}{Month Year -- Month Year}
      {Job Title}{City, State}
      \resumeItemListStart
        \resumeItem{Accomplishment one with quantified impact}
        \resumeItem{Accomplishment two using relevant keywords}
      \resumeItemListEnd
  \resumeSubHeadingListEnd

%-----------SKILLS-----------
\section{Technical Skills}
 \begin{itemize}[leftmargin=0.15in, label={}]
    \small{\item{
     \textbf{Languages}{: Python, Java, C++, JavaScript} \\
     \textbf{Frameworks}{: React, Node.js, Django, FastAPI} \\
     \textbf{Tools}{: Git, Docker, Kubernetes, AWS}
    }}
 \end{itemize}

\end{document}

Key observations: no graphics, no two-column layout, no custom fonts, contact information in plain text at the top, technical skills in a plain text list. Every element passes the copy-paste test.
Awesome-CV

Awesome-CV produces a polished, visually distinctive resume with a colored header bar and clean section dividers. It is widely available on Overleaf and popular in professional circles. The ATS risk is low when compiled with pdflatex and when the header color is implemented as LaTeX color rather than an image. Verify with the copy-paste test before submitting to ATS-heavy portals.
Moderncv

Moderncv is an established LaTeX package (available via CTAN) with several themes: classic, banking, casual, and oldstyle. The classic and banking themes are single-column and ATS-safe. The package is widely used in academic circles, where CV formatting conventions differ from industry resumes. For PhD applications, research roles, and academic job markets, Moderncv's structured format is appropriate.
Deedy CV

Deedy CV is visually distinctive and popular in computer science PhD programs. Its two-column layout, however, is a known ATS parsing risk. If you use Deedy CV for industry applications, test your output with the copy-paste method before submitting. For academic applications where the document goes directly to a faculty committee rather than through an ATS portal, this risk is less relevant.
The Three Edits That Fix Almost Any LaTeX Template

Community LaTeX templates are optimized for how they look, not for how they parse, and the authors were right to do that: most were written before parser screening was the default and were shared as typography, not as job-search infrastructure. The good news is that the failure modes repeat. Across the popular templates, three edits resolve the overwhelming majority of parsing problems, and none of them requires understanding the template's internals.
Edit 1: Delete the icon package

Templates that show a little phone or envelope beside your contact details are loading FontAwesome or a similar glyph package. Those glyphs occupy the same position as text but frequently extract as replacement characters or as nothing, which can take your phone number and email out with them. Look near the top of the file for a line resembling one of these:

\usepackage{fontawesome}      % or fontawesome5, academicons, etc.

% ...then further down, in the contact line:
\faPhone\ (512) 555-0142 \quad \faEnvelope\ jordan.avery@email.com

Remove the \usepackage line, then delete each \fa... command where it appears, leaving the text beside it intact. The result reads as plain characters and loses nothing a reader needs.
Edit 2: Collapse any side-by-side construction

This is the edit that matters most, because reading order damage is the failure that destroys meaning rather than just dropping a field. Search the file for minipage, multicol, tabular, and paracol. A tabular holding a genuine data table is fine. A tabular or minipage pair that positions your skills beside your experience is the problem:

% BEFORE: two streams, extracted in an unpredictable order
\begin{minipage}[t]{0.62\textwidth}
  \section{Experience} ...
\end{minipage}
\hfill
\begin{minipage}[t]{0.34\textwidth}
  \section{Skills} ...
\end{minipage}

% AFTER: one stream, unambiguous order
\section{Experience}
...
\section{Skills}
...

You lose the sidebar look and gain a document whose sections arrive in the sequence you intended. If the template used the sidebar to keep the resume to one page, recover the space by tightening margins with geometry rather than by restoring the columns.
Edit 3: Rename invented section headings

Designer-oriented templates like renaming sections. "Odyssey" for work history and "Arsenal" for skills look distinctive and leave the content underneath unlabeled, because classification looks for the conventional words. Change them back to Experience, Education, Skills, Projects. This is a pure find-and-replace and it costs you nothing that a hiring decision depends on.

One caveat on dates. Several templates place the date in a right-hand table cell, which detaches it from its role during parsing and can attach it to the wrong entry. Setting dates inline with \hfill on the same line as the job title avoids the problem entirely and looks identical.
Template    Needs edit 1 (icons)    Needs edit 2 (columns)  Needs edit 3 (headings)     Effort to make safe
Jake's Resume   No  No  No  None, ships safe
Awesome-CV  Yes     No  No  Minutes
Moderncv (classic)  Yes, theme dependent    No  No  Minutes
Moderncv (casual/banking)   Yes     Theme dependent     No  Moderate, prefer classic
Deedy CV    No  Yes, core to the design     Some variants   High, the layout is the template
Friggeri CV     Yes     Yes, graphic sidebar    Yes     Not worth it, start elsewhere

Read the last column as the actual recommendation. When a template needs all three edits, what remains afterwards is no longer that template, and you would have been faster starting from a single-column base. Our Overleaf CV template guide carries a complete minimal document you can paste into a blank project for exactly that case.
How to Use LaTeX Resume Templates on Overleaf

Overleaf is a browser-based LaTeX editor that requires no local installation. The free plan is sufficient for resume building. Here is the step-by-step process:

    Create a free Overleaf account at overleaf.com. No credit card required for the free tier.
    Browse the template gallery at overleaf.com/gallery and filter by "CV." Jake's Resume, Awesome-CV, and Moderncv are all available.
    Click "Open as Template" on your chosen template. Overleaf creates a copy in your account that you can edit directly.
    Edit the .tex source file in the left panel. Replace placeholder text with your actual information. The preview panel on the right updates automatically.
    Verify the compiler setting. In Overleaf, go to Menu (top left) and confirm "Compiler" is set to pdfLaTeX. This is the ATS-safe option.
    Compile and download. Click the green "Recompile" button to generate the PDF. Download via the PDF icon. The file is ready to submit.
    Run the copy-paste test on your downloaded PDF before submitting to any application portal.

Overleaf collaboration tip: The free Overleaf plan supports one collaborator per project. If you want someone else to review or edit your resume source, you can share a link. For a resume this is usually sufficient.
Compile Errors You Will Hit, and What They Actually Mean

The gap between downloading a LaTeX template and having a resume is usually one confusing error message. LaTeX errors are notoriously bad at pointing to the real problem: the line number it reports is where the compiler finally gave up, which is often far from where you broke something. Five errors account for most of what goes wrong on a resume template, and each has a reliable fix.
Error   What it usually means   Fix
Undefined control sequence  You used a command the document does not know, most often because you deleted a \usepackage line that defined it, or the template expects a package Overleaf has not loaded.    Read which command it names. If you removed the package deliberately, remove its commands too rather than restoring it.
Missing $ inserted  An unescaped special character in ordinary text. Almost always a bare %, &, #, or _ in a company name or a metric.  Escape it with a backslash: write \%, \&, \#, \_. This is the single most common resume-specific error, because achievements are full of percent signs.
File ... not found  The template references an asset you do not have, typically a logo, a photo, or a .cls class file that lived in the original repository.    Upload the missing file, or delete the line that includes it. For a resume, a missing logo is usually one you did not want anyway.
\begin{itemize} ended by \end{document}     An unclosed environment. You deleted an \end{itemize} while removing a bullet, so LaTeX ran to the end of the file looking for it.  Find the section you last edited and check every \begin has a matching \end. The reported line number is not where the problem is.
Overfull \hbox  A warning rather than an error, and the document still compiles. Something is too wide for the line, usually a long URL or an unbroken skill list.  Safe to ignore unless you can see text running into the margin. If you can, shorten the line or wrap the URL in \url{}.

The escaping rule deserves emphasis because it bites resume writers specifically. Quantified achievements are exactly where a bare percent sign appears, and LaTeX treats % as the start of a comment. Write "reduced churn by 30%" unescaped and LaTeX silently swallows the rest of that line, so the bullet compiles without error and comes out truncated. That is worse than a crash, because nothing tells you it happened. Always write 30\%.

One workflow habit prevents most of this: recompile after every small edit rather than making ten changes and then building. When the document breaks you will know exactly which change did it, which turns a twenty-minute hunt into a five-second undo.
LaTeX vs Word vs Google Docs: When to Use Each
Situation   Recommended Format  Reason
Software engineering (new grad / internship)    LaTeX (Jake's Resume)   Industry standard; ATS-safe; signals competence
Academic applications (PhD, postdoc, faculty)   LaTeX (Moderncv or Awesome-CV)  Expected format; CV conventions differ from industry
Quantitative finance, data science  LaTeX or Word   Either accepted; LaTeX preferred for research-adjacent roles
Corporate / non-technical roles     Word (.docx) or Google Docs     DOCX parses more reliably across legacy ATS systems
Recruiter submission (staffing agency)  Word (.docx)    Recruiters often edit candidate resumes; .docx is required
Creative / design roles     PDF from InDesign or Canva  Visual presentation outweighs ATS concerns for these roles
Federal government applications     Plain text or USAJobs builder   USAJobs has specific format requirements; LaTeX is overkill
ATS Testing Your LaTeX Resume

Compiling successfully and producing a PDF is not the same as passing ATS. Here is the three-step testing process:
Step 1: The copy-paste test

Open your compiled PDF. Select all text (Ctrl+A / Cmd+A). Paste into a plain text editor. Check: Is your name at the top? Does your work history read in chronological order? Are your skills listed coherently? If the pasted text is scrambled or missing sections, your ATS extraction will fail.
Step 2: Application portal preview

Many ATS portals (Workday, Greenhouse, Lever) show a preview of the parsed resume before you submit. Use this preview to check that your contact information, work history, and skills sections appear as expected. If the portal shows garbled or missing text in the preview, do not submit until you resolve the issue.
Step 3: Job-specific ATS scoring

Even a perfectly parsed LaTeX resume can score poorly against a specific job if it lacks the right keywords, skill terminology, or job title alignment. After confirming your PDF parses cleanly, run it through an ATS checker against the actual job description you are targeting.

Resume Optimizer Pro's free ATS checker scores your resume against the specific job posting using the seven-category model enterprise ATS platforms use: skills, job titles, education, certifications, management level, industries, and languages. This is the step most LaTeX resume guides skip entirely.
Frequently Asked Questions

It depends on the template and how it is exported. Single-column LaTeX resumes compiled with pdflatex and exported as standard PDF are generally parseable by modern ATS. Multi-column layouts, custom fonts loaded as images, and graphics-heavy templates can fail ATS parsing. Always test your exported PDF with an ATS checker before applying.

Jake's Resume is the most widely used LaTeX resume template among software engineers. Awesome-CV is popular for its polished look. Moderncv is preferred in academic circles. All three are available on Overleaf.

For software engineers applying to tech companies, LaTeX (specifically Jake's Resume) is widely accepted and signals technical competence. For non-technical roles or roles using older ATS systems, Word-format resumes are safer. If you use LaTeX, always test the exported PDF for ATS compatibility.

Yes. Overleaf offers a free tier that includes access to all LaTeX resume templates in its gallery. You can compile, edit, and export PDF resumes without installing LaTeX locally. The free plan supports one collaborator per project.

Use pdflatex. It produces PDF output with proper text encoding that ATS systems can extract reliably. XeLaTeX and LuaLaTeX are useful for custom font loading and multilingual documents, but they can produce PDF output that some ATS parsers cannot read correctly. In Overleaf, you can check and change the compiler under Menu.

Open your compiled PDF, select all text (Ctrl+A), and paste into a plain text editor. If the text reads logically from top to bottom with your name, contact info, work history, and skills in order, your ATS extraction will work. Then upload the PDF to Resume Optimizer Pro's free ATS checker with the target job description to see your job-specific match score.

Yes, if you are applying through an online portal. Icon glyphs sit where text should be and frequently extract as replacement characters or as nothing at all, which can take your phone number and email out with them. Losing contact details is the most expensive parsing failure there is, because a strong match nobody can reply to is worth nothing. Delete the \usepackage{fontawesome} line and remove each \fa... command, leaving the text beside it. Your contact line then reads as plain characters and no human reader misses the icons.

Not for portal applications, regardless of how it is built. The risk comes from the compiled PDF's reading order, not from the LaTeX construct that produced it, so minipage, multicol, paracol and a layout tabular all carry the same problem. Extraction flattens the page into one linear stream, and a two-column design gives that stream no reliable sequence: your job titles can interleave with your skills. The content is all technically present, which is what makes this failure so hard to notice. Two-column LaTeX is fine when a human opens the PDF directly, such as an emailed attachment or a conference handout.

Submit the PDF unless the employer explicitly asks for a Word file. A pdflatex-compiled PDF from a single-column template has a clean text layer and parses reliably, and PDF is the default expectation for online applications. Converting LaTeX to DOCX is the worse path: the available converters produce documents full of text boxes and irregular spacing, and text boxes are among the structures parsers handle worst, so you can convert a safe document into an unsafe one. If a Word file is genuinely required, rebuild the content in Word using ordinary headings and paragraphs rather than converting.
