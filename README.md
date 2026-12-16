# recipeagent — Recipe Agent

Send in a recipe from anywhere (social video, a recipe site, photos, text) and get back one structured recipe with
a tabular step layout, tags, ratings for each person, feedback-driven variations, a grocery list, and nutrition
from healthagent.

- **Interfaces:** Slack app `recipe-agent` and https://recipes.claytondavis.dev (Google sign-in)
- **Runtime:** AWS serverless, us-east-1, dedicated account (same stack as `../cholesterol-app`)
- **Repo:** github.com/davis190/recipe-app
- **Status:** phase 1 (web, Google sign-in, people, households, cookbooks). Developer guide: [`CLAUDE.md`](CLAUDE.md)

Spec: [`docs/SPEC.md`](docs/SPEC.md) · Decisions: [`docs/DECISIONS.md`](docs/DECISIONS.md)
