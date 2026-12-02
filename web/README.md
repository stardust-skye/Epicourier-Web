## Requirements

node.js >= 20.x.x

- [Install Node.js](https://nodejs.org/en/download)

TypeScript

- [Install TypeScript](https://www.typescriptlang.org/download/)

## Getting Started

```bash
npm install
npm run dev:full     # Start both frontend + backend
# Or start separately:
npm run dev          # Start only frontend (http://localhost:3000)
npm run dev:backend  # Start only backend (http://localhost:8000)
```

Open [http://localhost:3000](http://localhost:3000) with your browser to see the result.

### Local inventory demo (no Supabase)

From `web`, run `npm run dev:full`. This starts both app parts and enables a local-only
demo mode for Inventory and Shopping Lists; these demo flows do not connect to Supabase.
Sign in at [http://localhost:3000/signin](http://localhost:3000/signin) with:

- Email: `demo@epicourier.local`
- Password: `demo123`

The demo starts with 3 kg of rice and a 2 kg minimum, plus a "Demo Shopping List".
Use 1.5 kg from Inventory to see 1.5 kg remaining and the low-stock indicator, then
choose **Restock Low Stock** and add the 0.5 kg shortfall to the demo list. Restocking
does not increase inventory. The demo data is stored locally in
`.local-demo-data.json` and reset each time `npm run dev:full` starts.

## Test

```bash
npm test
```

## Deploy on Vercel

The easiest way to deploy your Next.js app is to use the [Vercel Platform](https://vercel.com/new?utm_medium=default-template&filter=next.js&utm_source=create-next-app&utm_campaign=create-next-app-readme) from the creators of Next.js.

Check out our [Next.js deployment documentation](https://nextjs.org/docs/app/building-your-application/deploying) for more details.
