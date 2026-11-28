---
title: "Simple Resume: Generate PDF, HTML, and LaTeX resumes from a simple YAML config file"
author: uhgrippa
published: "2025-11-12T06:20:24.033Z"
source: "https://www.reddit.com/r/Python/comments/1ouxq8q/simple_resume_generate_pdf_html_and_latex_resumes/"
site: reddit.com
saved: "2026-09-27T23:58:21.422Z"
---
Github: [https://github.com/athola/simple-resume](https://github.com/athola/simple-resume)

This is a solved problem but I figured I'd implement a resume generation tool with a bit more flexibility and customization available vs the makefile/shell options I found and the out-of-date python projects available in the same realm. It would be awesome to get some other users to check it out and provide critical feedback to improve the tool for the open source community to make simple and elegant resumes without having to pay for it through a resume generation site.

What My Project Does:

This is a CLI tool which allows for defining resume content in a single YAML file and then generating PDF, HTML, or LaTeX rendered resumes from it. The idea is to write the configuration once, then be able to render it in a variety of different iterations.

Target Audience:

Jobseekers, students, academia

Comparison:

pyresume generates latex, has not been updated in 8 years

resume-parser appears to be out of date as well, 5 years since most recent update

resume-markdown has been recently updated and closely matches the goals of this project; there are some differentiators between resume-markdown and this project from a ease of use perspective where the default CSS/HTML doesn't require much modification to output a nice looking resume out of the box. I'd like to support more default style themes to expand upon this.

Some key details:

It comes with a few templates and color schemes that you can customize.

For academic use, the LaTeX output gives you precise typesetting control.

There's a Python API if you want to generate resumes programmatically. It's designed to have a limited surface area to not expose inner workings, only the necessary structures as building blocks.

The codebase has over 90% test coverage and is fully type-hinted. I adhered to a functional core, imperative shell architecture.

Example YAML:

  template: resume\_base
  full\_name: Jane Doe
  job\_title: Software Engineer
  email: jane@example.com
  config:
    color\_scheme: "Professional Blue"

  body:
    experience:
      - title: Senior Engineer
        company: TechCorp
        start: 2022
        end: Present
        description: |
          - Led microservices architecture serving 1M+ users
          - Improved performance by 40% through optimization

Generate:

  uv run simple-resume generate --format pdf --open

---

## Comments

> **prodleni** • [14 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nof48sk/) • 2025-11-12
> 
> NOT SLOP!!!
> 
> > **uhgrippa** • [10 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nof5069/) • 2025-11-12
> > 
> > Thank you! I had portions that were AI-assisted, such as writing tests, but a large portion of the codebase I wrote and maintained myself.
> > 
> > > **lunatuna215** • [1 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/noklspb/) • 2025-11-13
> > > 
> > > Hey as a very rabid and proud anti-AI person myself I can already tell that you have a vibe I can mesh with. I've taken an intentional "it's all bad" approach from my end due to scaling, unethical datasets, blah blah... my point is, your comment manifested this idea of "AI-assisted DX" or something like that. I could go on but I guess all I'm saying is that like the idea of a distinction between ANY of the codebase and tests, because it would establish a formality where anyone working on tests could go fuckin NUTS with an LLM without much concern since years are often disposable in the long term. But regulating the code as having to be written by hand would sorta get the best of both worlds in a very, very clean way.
> > > 
> > > > **uhgrippa** • [1 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nolc0hj/) • 2025-11-13
> > > > 
> > > > As with anything I think it's good to approach it with caution and use in controllable areas with moderation so you can both understand and monitor its fluctuations
> > > > 
> > > > > **lunatuna215** • [2 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/noljrak/) • 2025-11-13
> > > > > 
> > > > > Sounds like you've found your balance, good job! I think there's plenty of room to simply not use it, too. As long as the narrative isn't around inevitability or the goals of the corporations that run the models.

> **Honest\_Cheesecake158** • [4 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nopy4h7/) • 2025-11-13
> 
> Very nice. Quite similar to [rendercv](https://github.com/rendercv/rendercv).
> 
> > **uhgrippa** • [1 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nornef8/) • 2025-11-14
> > 
> > It does appear to be very similar, using weasyprint and jinja2 with this project vs. typst on the other; hopefully with further feature updates I can differentiate a bit to provide additional value

> **c\_is\_4\_cookie** • [6 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nofqb4y/) • 2025-11-12
> 
> Dang. That is a cool project. I love the idea of keeping everything documented in a simple format that can be swapped easily 
> 
> > **uhgrippa** • [4 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nohlbwc/) • 2025-11-12
> > 
> > Appreciate the kind words, my goal is to make it easy to keep your resume in source control and have it be easily modifiable and viewable as it changes over time.

> **reightb** • [1 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nogctr6/) • 2025-11-12
> 
> I have a similar but more contrived setup where I use javascript to parse my json resume and display it in HTML. That can then be saved as pdf! Yours is more portable!
> 
> > **uhgrippa** • [2 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nohlfnm/) • 2025-11-12
> > 
> > I do want to support the \`jsonresume\` format! Need to add an issue. Is that what you're using?
> > 
> > > **reightb** • [1 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nojdsl4/) • 2025-11-12
> > > 
> > > I rolled my own a long time ago It was more or less required because my resume can be generated in two languages so I have a mapping and translations
> > > 
> > > > **reightb** • [1 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nok69lt/) • 2025-11-13
> > > > 
> > > > Actually I've just verified and it's just Django from a while ago and some jinja2 templates
> > > > 
> > > > > **uhgrippa** • [2 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nolbuyi/) • 2025-11-13
> > > > > 
> > > > > Nice, yeah having a Django webserver is a good approach too, especially if you want a live preview mode on an endpoint to see how the HTML looks while editing before doing the final generation

> **quocphu1905** • [1 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nojbs5y/) • 2025-11-12
> 
> But ModernCV exist on Latex tho...
> 
> > **uhgrippa** • [3 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nojda5v/) • 2025-11-12
> > 
> > You can definitely use ModernCV if you only want your resume to be .tex formatted. This project adds in additional features over generating latex format. Not claiming to not reinvent the wheel here (I am) but having options isn't a bad thing. Use whatever works best for you.

> **fenghuangshan** • [1 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nolbxe4/) • 2025-11-13
> 
> does it provide different templates?
> 
> > **uhgrippa** • [2 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nolco33/) • 2025-11-13
> > 
> > Just the split bar template at the moment as a default - if you see a cool format you want to see supported from a different resume template please create an issue and I'll look into adding it as a default template
> > 
> > > **uhgrippa** • [1 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nolcydt/) • 2025-11-13
> > > 
> > > You can modify the CSS yourself to change the look but it isn't very user friendly to completely change the look/design of the template yet. I'm working on making the CSS more standalone rather than inline with this issue: [https://github.com/athola/simple-resume/issues/2](https://github.com/athola/simple-resume/issues/2)

> **kozmic\_jazz** • [1 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/nos3igf/) • 2025-11-14
> 
> I can see some open issues on GitHub. Is this project open to contributions? Can we contribute?
> 
> > **uhgrippa** • [1 points](https://reddit.com/r/Python/comments/1ouxq8q/comment/notonal/) • 2025-11-14
> > 
> > Yes feel free to contribute! I'm still working on some good first tasks, the current issues need to be broken up a bit to have subtasks as good first tasks, which I'll tackle this weekend.