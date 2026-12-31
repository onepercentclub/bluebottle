from django.utils.translation import pgettext, pgettext_lazy

from bluebottle.activities.messages.reviewer import ReviewerActivityNotification


class FundingSubmittedReviewerMessage(ReviewerActivityNotification):
    """
    Notify platform managers that a new crowdfunding campaign has been submitted as is ready to be reviewed.
    """
    subject = pgettext(
        "platform-email",
        "A new crowdfunding campaign is ready to be reviewed on {site_name}"
    )
    template = 'messages/funding/reviewer/campaign_submitted'

    action_title = pgettext("platform-email", "View campaign")


class FundingPayoutReadyReviewerMessage(ReviewerActivityNotification):
    """
    Notify platform managers that a crowdfunding campaign has ended and its payout is ready to be approved.
    """
    subject = pgettext_lazy(
        "platform-email",
        "Crowdfunding campaign \"{title}\" has ended and its payout is ready to be approved on {site_name}"
    )
    template = 'messages/funding/reviewer/payout_ready'

    action_title = pgettext_lazy("platform-email", "View campaign")
