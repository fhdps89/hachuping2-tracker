async function dispatchWorkflow(env, scheduledTime) {
  if (!env.GITHUB_TOKEN) {
    console.log(
      JSON.stringify({
        event: "dispatch_skipped",
        reason: "missing_github_token",
        scheduledTime,
      })
    );
    return;
  }

  const owner = env.GITHUB_OWNER;
  const repo = env.GITHUB_REPO;
  const workflow = env.GITHUB_WORKFLOW;
  const ref = env.GITHUB_REF || "main";
  const url = `https://api.github.com/repos/${owner}/${repo}/actions/workflows/${workflow}/dispatches`;

  const res = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "hachuping2-hourly-trigger",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref }),
  });

  if (!res.ok) {
    const body = await res.text();
    console.log(
      JSON.stringify({
        event: "dispatch_failed",
        status: res.status,
        scheduledTime,
        body: body.slice(0, 500),
      })
    );
    throw new Error(`GitHub dispatch failed (${res.status}): ${body}`);
  }

  console.log(
    JSON.stringify({
      event: "dispatch_ok",
      status: res.status,
      scheduledTime,
      repo: `${owner}/${repo}`,
      workflow,
      ref,
    })
  );
}

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(dispatchWorkflow(env, event.scheduledTime));
  },

  async fetch() {
    return new Response("hachuping2-hourly-trigger OK", { status: 200 });
  },
};
