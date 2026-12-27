"""Curated, factual service-page copy used by the marketplace detail route."""

_BASE_FAQ = [
    ("How does ordering work?", "Choose a package, submit the project brief and review the order summary. WoodsClub then continues the discussion in a private Discord ticket."),
    ("Do I pay on this website?", "No. This website records your selected package and project requirements. Payment is discussed and confirmed through the official WoodsClub Discord ticket."),
    ("Can the scope be adjusted?", "Use the project brief to describe your requirements. Any scope or price changes are discussed and confirmed before work proceeds."),
]

SERVICE_DETAIL_CONTENT = {
    "website-development": {
        "eyebrow": "DIGITAL EXPERIENCES / WEB",
        "headline": "Websites built around the way your business works.",
        "intro": "From focused landing pages to multi-page business experiences, define the structure, content and visual direction before selecting a development package.",
        "highlights": ["Responsive layouts for phones, tablets and desktops", "Clear page structure and navigation", "Forms and integrations scoped to your project", "Deployment and handover requirements discussed up front"],
        "faqs": _BASE_FAQ,
    },
    "app-development": {
        "eyebrow": "DIGITAL EXPERIENCES / APPLICATIONS",
        "headline": "Purpose-built applications, from first screen to release.",
        "intro": "Describe your target platform, core user journeys and essential features so the right application scope can be agreed before development.",
        "highlights": ["Android, iOS or cross-platform scope", "User flows and screen planning", "Backend and API requirements captured", "Release and maintenance needs discussed"],
        "faqs": _BASE_FAQ,
    },
    "discord-bot-development": {
        "eyebrow": "COMMUNITY SYSTEMS / DISCORD",
        "headline": "A Discord bot designed for your community's workflow.",
        "intro": "Plan moderation, automation, tickets, utility commands and integrations around the way your server is actually operated.",
        "highlights": ["Custom commands and interaction flows", "Moderation and safety automation", "Ticketing and community utilities", "External APIs and integrations scoped clearly"],
        "faqs": _BASE_FAQ,
    },
    "minecraft-server": {
        "eyebrow": "GAME INFRASTRUCTURE / SERVER",
        "headline": "A Minecraft server configured for reliable play.",
        "intro": "Share your edition, software, host and expected player capacity to define a server setup that fits your community.",
        "highlights": ["Java, Bedrock or cross-play requirements", "Server software and version planning", "Performance and configuration review", "Plugin stack and launch checklist"],
        "faqs": _BASE_FAQ,
    },
    "minecraft-plugin": {
        "eyebrow": "GAME SYSTEMS / PLUGIN ENGINEERING",
        "headline": "Custom Minecraft mechanics, engineered for your server.",
        "intro": "Describe the gameplay, commands, permissions and configuration you need. The project brief helps establish compatibility and scope.",
        "highlights": ["Paper, Spigot or compatible platform scope", "Custom gameplay and server mechanics", "Configurable messages and settings", "Version compatibility and testing requirements"],
        "faqs": _BASE_FAQ,
    },
    "minecraft-setup": {
        "eyebrow": "GAME INFRASTRUCTURE / SERVER SETUP",
        "headline": "A complete server experience, planned from the ground up.",
        "intro": "Set out your game mode, player experience and required systems so the server structure and configuration can be planned together.",
        "highlights": ["Game mode and progression planning", "Plugin selection and configuration", "Roles, permissions and spawn structure", "Launch readiness and handover scope"],
        "faqs": _BASE_FAQ,
    },
    "minecraft-development": {
        "eyebrow": "GAME SYSTEMS / CUSTOM DEVELOPMENT",
        "headline": "Distinctive gameplay systems for your Minecraft world.",
        "intro": "Bring a mechanic, progression loop or integration idea. We will use the project brief to define behavior, compatibility and delivery scope.",
        "highlights": ["Custom mechanics and progression systems", "Server-side integrations", "Configurable gameplay behavior", "Compatibility and performance requirements"],
        "faqs": _BASE_FAQ,
    },
    "discord-server-development": {
        "eyebrow": "COMMUNITY SYSTEMS / SERVER DESIGN",
        "headline": "A Discord community with structure and purpose.",
        "intro": "Plan channels, roles, onboarding, moderation and automation around your community's identity and operating needs.",
        "highlights": ["Channel and category architecture", "Roles and permission planning", "Onboarding and moderation setup", "Community utilities and automation"],
        "faqs": _BASE_FAQ,
    },
    "other": {
        "eyebrow": "CUSTOM PROJECTS / WOODSCLUB",
        "headline": "Have a different idea? Start with the outcome.",
        "intro": "Tell us what you want to build, who it is for and what success should look like. The team can discuss a suitable scope in Discord.",
        "highlights": ["A clear project brief", "Requirements and constraints review", "Scope and delivery discussion", "Private Discord order coordination"],
        "faqs": _BASE_FAQ,
    },
}
