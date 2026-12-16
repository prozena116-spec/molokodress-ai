def get_buffer_channels():
    # Шаг 1. Получаем список организаций
    organizations_query = """
    query GetOrganizations {
        account {
            organizations {
                id
                name
                ownerEmail
            }
        }
    }
    """

    organizations_data = buffer_graphql(organizations_query)

    if not organizations_data or "error" in organizations_data:
        return {
            "organizations_error": organizations_data.get("error")
            if isinstance(organizations_data, dict)
            else str(organizations_data)
        }

    organizations = (
        organizations_data
        .get("account", {})
        .get("organizations", [])
    )

    if not organizations:
        return {
            "organizations": [],
            "message": "Buffer не вернул доступных организаций."
        }

    # Шаг 2. Получаем каналы отдельно для каждой организации
    result = []

    for organization in organizations:
        organization_id = organization["id"]

        channels_query = f"""
        query GetChannels {{
            channels(input: {{
                organizationId: "{organization_id}"
            }}) {{
                id
                name
                displayName
                service
                isQueuePaused
            }}
        }}
        """

        channels_data = buffer_graphql(channels_query)

        if not channels_data or "error" in channels_data:
            result.append({
                "organization": organization["name"],
                "organization_id": organization_id,
                "error": (
                    channels_data.get("error")
                    if isinstance(channels_data, dict)
                    else str(channels_data)
                )
            })
            continue

        result.append({
            "organization": organization["name"],
            "organization_id": organization_id,
            "channels": channels_data.get("channels", [])
        })

    return {
        "organizations_count": len(organizations),
        "results": result
    }
