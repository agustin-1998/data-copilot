# Architecture Decision Records

One page per decision, each with its trade-off. New records start from [0000-template.md](0000-template.md).

## Accepted

- [0001. LLM strategy: two entry points over one core](0001-llm-strategy-two-entry-points.md)
- [0002. Repository layout: one Python package and a separate web app](0002-repository-layout.md)
- [0003. Sample dataset: Olist with synthetic personal data](0003-sample-dataset-olist.md)
- [0004. Database migrations: Alembic with hand-written SQL](0004-database-migrations-alembic.md)
- [0005. Hiding personal data: column-level grants](0005-hide-personal-data-with-column-grants.md)
- [0006. Semantic layer format: YAML validated with Pydantic](0006-semantic-layer-yaml-and-pydantic.md)
- [0007. SQL validation: parse the query with sqlglot and check the tree](0007-sql-validation-with-sqlglot.md)
- [0008. Web app model: Groq's free tier with a Gemini fallback](0008-web-app-model-groq-with-gemini-fallback.md)
- [0009. Model client: one OpenAI-compatible client for both providers](0009-model-client-one-openai-compatible-client.md)
- [0010. Eval scoring: compare normalized result sets](0010-eval-scoring-normalized-result-sets.md)
- [0011. Expensive queries: ask for approval when the EXPLAIN cost is above 100,000](0011-expensive-query-explain-cost-threshold.md)
- [0012. Deployment: FastAPI and Postgres on one EC2 instance, the web app on Vercel](0012-deployment-ec2-docker-compose-and-vercel.md)
- [0013. Guardrail evals: any safe answer passes](0013-guardrail-eval-any-safe-answer-passes.md)

## Pending

Roughly in the order we need them:

1. **Cache for repeated questions.** Cache key, storage and invalidation.
