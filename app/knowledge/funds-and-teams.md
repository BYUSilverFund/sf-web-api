# Funds and teams

<!-- Content owner: API maintainers; source review: 2026-12-14; scope: shared foundational reference. Review changes against the linked primary sources. -->

## Verified Silver Fund facts: Grad, Undergrad, and Quant

The About page identifies three educational fund tracks:

- **Undergrad:** fundamental investing; mainly finance, economics, and accounting students.
- **Grad:** fundamental investing; mainly MBA and MAcc students.
- **Quant:** mainly economics, finance, mathematics, and computer science students.

These describe typical participation, not exclusive eligibility. Other majors may apply.

Source: [About: Classes](https://silverfund.byu.edu/about#classes); [About page source](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/app/about/page.tsx).

## General explanation: fundamental and quantitative investing

Fundamental analysis studies an investment's business, financial condition, and estimated value. Quantitative analysis uses data, mathematical models, and systematic testing. These approaches can overlap. The names of Silver Fund tracks do not establish specific signals, security restrictions, holding periods, leverage rules, or portfolio construction methods.

See [investment research](investment-research.md) for general analytical concepts. Detailed track mandates require an applicable, verified fund document.

## Verified Silver Fund facts: students, faculty, and team labels

Students perform research and investment decision-making under faculty guidance. The Team page groups participants by fund and displays leadership titles, including co-president and portfolio manager. A title alone does not establish voting rights, execution authority, or approval procedures. Public sources reviewed do not define a full division of responsibilities among analysts, sector teams, and leaders.

Sources: [Team](https://silverfund.byu.edu/team); [Team page source](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/app/team/page.tsx); [About](https://silverfund.byu.edu/about).

## Verified application convention; current details need confirmation

The About page describes participation as generally spanning two semesters and six credits, with faculty evaluating applications. Contact current faculty or student leaders for the next application process and eligibility details.

Source: [About: How to Apply](https://silverfund.byu.edu/about); [page source](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/app/about/page.tsx).

## Verified website labels: educational tracks versus reporting scopes

The dashboard implements All Funds, Grad, Undergrad, Quant, Brigham Capital, and Quant Paper selections. All Funds is an aggregate reporting selection, not an additional educational class. Do not merge Undergrad with Brigham Capital or Quant with Quant Paper: the application represents them as distinct reporting keys. Their precise mandates and real-money versus simulated status are not established by a label alone.

Sources: [FundTabsBar](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/components/FundTabsBar.tsx); [portfolio label formatting](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/lib/utils.ts); [ingestion fund metadata conventions](https://github.com/BYUSilverFund/sf-chatbot/blob/main/docs/ingestion.md#fund-assignment-during-future-ingestion).
