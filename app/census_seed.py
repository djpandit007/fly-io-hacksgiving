"""The popular services the census grades: a name, the URL of its terms of service and, where known,
the URL of its privacy policy.

The census keys each service by the registrable domain of its terms URL, so no two entries share one;
of two products whose terms live on one company's domain, only the better known is listed. A wrong or
dead URL is caught when the census runs (a sanity check, then a search), not here.
"""

from __future__ import annotations

from typing import NamedTuple


class Seed(NamedTuple):
    name: str
    terms: str
    privacy: str = ""


SEEDS: tuple[Seed, ...] = (
    # Streaming
    Seed("Netflix", "https://help.netflix.com/legal/termsofuse", "https://help.netflix.com/legal/privacy"),
    Seed("Spotify", "https://www.spotify.com/us/legal/end-user-agreement/", "https://www.spotify.com/us/legal/privacy-policy/"),
    Seed("YouTube", "https://www.youtube.com/t/terms"),
    Seed("Disney+", "https://www.disneyplus.com/legal/subscriber-agreement", "https://privacy.thewaltdisneycompany.com/en/current-privacy-policy/"),
    Seed("Hulu", "https://www.hulu.com/subscriber_agreement", "https://privacy.thewaltdisneycompany.com/en/current-privacy-policy/"),
    Seed("HBO Max", "https://www.hbomax.com/terms-of-use"),
    Seed("Prime Video", "https://www.primevideo.com/help?nodeId=202095490"),
    Seed("Paramount+", "https://www.paramountplus.com/terms-of-use/"),
    Seed("Peacock", "https://www.peacocktv.com/terms"),
    Seed("Twitch", "https://www.twitch.tv/p/legal/terms-of-service/", "https://www.twitch.tv/p/legal/privacy-notice/"),
    # Social
    Seed("Facebook", "https://www.facebook.com/terms.php", "https://www.facebook.com/privacy/policy/"),
    Seed("Instagram", "https://help.instagram.com/581066165581870", "https://privacycenter.instagram.com/policy"),
    Seed("X", "https://x.com/en/tos", "https://x.com/en/privacy"),
    Seed("TikTok", "https://www.tiktok.com/legal/page/us/terms-of-service/en", "https://www.tiktok.com/legal/page/us/privacy-policy/en"),
    Seed("Snapchat", "https://snap.com/en-US/terms", "https://values.snap.com/privacy/privacy-policy"),
    Seed("Reddit", "https://redditinc.com/policies/user-agreement", "https://www.reddit.com/policies/privacy-policy"),
    Seed("Pinterest", "https://policy.pinterest.com/en/terms-of-service", "https://policy.pinterest.com/en/privacy-policy"),
    Seed("LinkedIn", "https://www.linkedin.com/legal/user-agreement", "https://www.linkedin.com/legal/privacy-policy"),
    Seed("Quora", "https://www.quora.com/about/tos", "https://www.quora.com/about/privacy"),
    Seed("Bluesky", "https://bsky.social/about/support/tos", "https://bsky.social/about/support/privacy-policy"),
    Seed("Tinder", "https://policies.tinder.com/terms/us/en", "https://policies.tinder.com/privacy/us/en"),
    Seed("Bumble", "https://bumble.com/en/terms", "https://bumble.com/en/privacy"),
    # Messaging
    Seed("WhatsApp", "https://www.whatsapp.com/legal/terms-of-service", "https://www.whatsapp.com/legal/privacy-policy"),
    Seed("Telegram", "https://telegram.org/tos", "https://telegram.org/privacy"),
    Seed("Signal", "https://signal.org/legal/"),
    Seed("Discord", "https://discord.com/terms", "https://discord.com/privacy"),
    Seed("Zoom", "https://www.zoom.com/en/trust/terms/", "https://www.zoom.com/en/trust/privacy/privacy-statement/"),
    Seed("Slack", "https://slack.com/main-services-agreement", "https://slack.com/trust/privacy/privacy-policy"),
    # Shopping and delivery
    Seed("Amazon", "https://www.amazon.com/gp/help/customer/display.html?nodeId=GLSBYFE9MGKKQXXM", "https://www.amazon.com/gp/help/customer/display.html?nodeId=GX7NJQ4ZB8MHFRNJ"),
    Seed("eBay", "https://www.ebay.com/help/policies/member-behaviour-policies/user-agreement?id=4259", "https://www.ebay.com/help/policies/member-behaviour-policies/user-privacy-notice-privacy-policy?id=4260"),
    Seed("Etsy", "https://www.etsy.com/legal/terms-of-use", "https://www.etsy.com/legal/privacy"),
    Seed("Walmart", "https://www.walmart.com/help/article/walmart-com-terms-of-use/3b75080af40340d6bbd596f116fae5a0", "https://corporate.walmart.com/privacy-security/walmart-privacy-notice"),
    Seed("Target", "https://www.target.com/c/terms-conditions/-/N-4sr7l", "https://www.target.com/c/target-privacy-policy/-/N-4sr7p"),
    Seed("Temu", "https://www.temu.com/terms-of-use.html", "https://www.temu.com/privacy-and-cookie-policy.html"),
    Seed("Shein", "https://us.shein.com/Terms-and-Conditions-a-399.html", "https://us.shein.com/Privacy-Security-Policy-a-282.html"),
    Seed("AliExpress", "https://terms.alicdn.com/legal-agreement/terms/suit_bu1_aliexpress/suit_bu1_aliexpress201909171350_82407.html"),
    Seed("Shopify", "https://www.shopify.com/legal/terms", "https://www.shopify.com/legal/privacy"),
    Seed("DoorDash", "https://help.doordash.com/legal/document?type=cx-terms-and-conditions&region=US&locale=en-US", "https://help.doordash.com/legal/document?type=cx-privacy-policy&region=US&locale=en-US"),
    Seed("Instacart", "https://www.instacart.com/terms", "https://www.instacart.com/privacy"),
    # Travel and rides
    Seed("Uber", "https://www.uber.com/legal/en/document/?name=general-terms-of-use&country=united-states&lang=en", "https://www.uber.com/legal/en/document/?name=privacy-notice&country=united-states&lang=en"),
    Seed("Lyft", "https://www.lyft.com/terms", "https://www.lyft.com/privacy"),
    Seed("Airbnb", "https://www.airbnb.com/help/article/2908", "https://www.airbnb.com/help/article/2855"),
    Seed("Booking.com", "https://www.booking.com/content/terms.html", "https://www.booking.com/content/privacy.html"),
    Seed("Expedia", "https://www.expedia.com/terms-of-service", "https://www.expedia.com/privacy"),
    Seed("Tripadvisor", "https://tripadvisor.mediaroom.com/us-terms-of-use", "https://tripadvisor.mediaroom.com/us-privacy-policy"),
    Seed("Vrbo", "https://www.vrbo.com/legal/terms-and-conditions"),
    # Productivity
    Seed("Google", "https://policies.google.com/terms", "https://policies.google.com/privacy"),
    Seed("Microsoft", "https://www.microsoft.com/en-us/servicesagreement", "https://privacy.microsoft.com/en-us/privacystatement"),
    Seed("Apple", "https://www.apple.com/legal/internet-services/itunes/us/terms.html", "https://www.apple.com/legal/privacy/en-ww/"),
    Seed("Dropbox", "https://www.dropbox.com/terms", "https://www.dropbox.com/privacy"),
    Seed("Notion", "https://www.notion.com/notion/terms", "https://www.notion.com/notion/privacy"),
    Seed("Evernote", "https://evernote.com/legal/terms-of-service", "https://evernote.com/legal/privacy-policy"),
    Seed("Canva", "https://www.canva.com/policies/terms-of-use/", "https://www.canva.com/policies/privacy-policy/"),
    Seed("Figma", "https://www.figma.com/legal/tos/", "https://www.figma.com/legal/privacy/"),
    Seed("Adobe", "https://www.adobe.com/legal/terms.html", "https://www.adobe.com/privacy/policy.html"),
    Seed("GitHub", "https://docs.github.com/en/site-policy/github-terms/github-terms-of-service", "https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement"),
    Seed("Grammarly", "https://www.grammarly.com/terms", "https://www.grammarly.com/privacy-policy"),
    Seed("Duolingo", "https://www.duolingo.com/terms", "https://www.duolingo.com/privacy"),
    Seed("Strava", "https://www.strava.com/legal/terms", "https://www.strava.com/legal/privacy"),
    Seed("Yelp", "https://terms.yelp.com/tos/en_us/20200101_en_us/", "https://terms.yelp.com/privacy/en_us/20200101_en_us/"),
    # AI assistants
    Seed("ChatGPT", "https://openai.com/policies/terms-of-use/", "https://openai.com/policies/privacy-policy/"),
    Seed("Claude", "https://www.anthropic.com/legal/consumer-terms", "https://www.anthropic.com/legal/privacy"),
    Seed("Perplexity", "https://www.perplexity.ai/hub/legal/terms-of-service", "https://www.perplexity.ai/hub/legal/privacy-policy"),
    Seed("Midjourney", "https://docs.midjourney.com/hc/en-us/articles/32083055291277-Terms-of-Service", "https://docs.midjourney.com/hc/en-us/articles/32083472637453-Privacy-Policy"),
    Seed("Character.AI", "https://policies.character.ai/tos", "https://policies.character.ai/privacy"),
    Seed("Grok", "https://x.ai/legal/terms-of-service", "https://x.ai/legal/privacy-policy"),
    # Finance
    Seed("PayPal", "https://www.paypal.com/us/legalhub/paypal/useragreement-full", "https://www.paypal.com/us/legalhub/paypal/privacy-full"),
    Seed("Venmo", "https://venmo.com/legal/us-user-agreement/", "https://venmo.com/legal/us-privacy-policy/"),
    Seed("Cash App", "https://cash.app/legal/us/en-us/tos", "https://cash.app/legal/us/en-us/privacy"),
    Seed("Robinhood", "https://robinhood.com/us/en/support/articles/robinhood-terms-and-conditions/", "https://robinhood.com/us/en/support/articles/privacy-policy/"),
    Seed("Coinbase", "https://www.coinbase.com/legal/user_agreement/united_states", "https://www.coinbase.com/legal/privacy"),
    Seed("Klarna", "https://www.klarna.com/us/legal/", "https://www.klarna.com/us/privacy/"),
    Seed("Wise", "https://wise.com/us/legal/terms-of-use", "https://wise.com/us/legal/global-privacy-policy"),
    Seed("Stripe", "https://stripe.com/legal/ssa", "https://stripe.com/privacy"),
    # Gaming
    Seed("Steam", "https://store.steampowered.com/subscriber_agreement/", "https://store.steampowered.com/privacy_agreement/"),
    Seed("Epic Games", "https://www.epicgames.com/site/en-US/tos", "https://www.epicgames.com/site/en-US/privacypolicy"),
    Seed("Roblox", "https://en.help.roblox.com/hc/en-us/articles/115004647846-Roblox-Terms-of-Use", "https://en.help.roblox.com/hc/en-us/articles/115004630823-Roblox-Privacy-and-Cookie-Policy"),
    Seed("PlayStation", "https://www.playstation.com/en-us/legal/psn-terms-of-service/", "https://www.playstation.com/en-us/legal/privacy-policy/"),
    Seed("Nintendo", "https://accounts.nintendo.com/term_chooser/eula", "https://www.nintendo.com/us/privacy-policy/"),
    Seed("EA", "https://www.ea.com/legal/user-agreement", "https://www.ea.com/legal/privacy-policy"),
    # The companies behind the hackathon
    Seed("Fly.io", "https://fly.io/legal/terms-of-service/", "https://fly.io/legal/privacy-policy/"),
    Seed("TypeSafe", "https://typesafe.ai/terms"),
    Seed("Box", "https://www.box.com/legal/termsofservice", "https://www.box.com/legal/privacypolicy"),
    Seed("Pinecone", "https://www.pinecone.io/legal/", "https://www.pinecone.io/privacy/"),
    Seed("Ollama", "https://ollama.com/terms", "https://ollama.com/privacy"),
    Seed("Apify", "https://docs.apify.com/legal/general-terms-and-conditions", "https://docs.apify.com/legal/privacy-policy"),
)
