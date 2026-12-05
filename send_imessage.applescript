-- Arguments contain only a private temporary directory, never phone/body text.
on run argv
    set payloadDirectory to item 1 of argv
    set targetHandle to read POSIX file (payloadDirectory & "/recipient.txt") as «class utf8»
    set targetAccountID to read POSIX file (payloadDirectory & "/account.txt") as «class utf8»
    set bodyText to read POSIX file (payloadDirectory & "/body.txt") as «class utf8»
    with timeout of 10 seconds
        tell application "Messages"
            set matchingAccounts to accounts whose id is targetAccountID and service type is iMessage
            if (count of matchingAccounts) is not 1 then error "configured_iMessage_account_missing" number -90001
            set sendingAccount to item 1 of matchingAccounts
            if not (enabled of sendingAccount) then error "configured_iMessage_account_disabled" number -90001
            if connection status of sendingAccount is not connected then error "iMessage_account_disconnected" number -90002
            set destination to participant targetHandle of sendingAccount
            send bodyText to destination
        end tell
    end timeout
    return "submitted"
end run
