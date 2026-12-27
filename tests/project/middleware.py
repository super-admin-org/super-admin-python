def reads_the_form(get_response):
    def middleware(request):
        request.POST  # noqa: B018
        return get_response(request)

    return middleware
