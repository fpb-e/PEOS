"""Three synthetic assessments for tests of the DivisionRuntime compatibility API."""


def compat_review(request):
    if set(request['consider_before_conclusion']) != {'MELCHIOR', 'BALTHASAR', 'CASPER'}:
        raise AssertionError('incomplete assessment request')
    return {role: dict(summary=role + ' synthetic assessment', material=False,
                       evidence_refs=[request.get('turn_id', 'SYNTHETIC-OPTIONAL')], dissent=False)
            for role in ('MELCHIOR', 'BALTHASAR', 'CASPER')}
