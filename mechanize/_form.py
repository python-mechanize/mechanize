from __future__ import absolute_import

import re
from collections import defaultdict

from ._form_controls import (HTMLForm, Label, compress_whitespace,
                             form_encoding, form_enctype, form_method,
                             normalize_line_endings, text_direction)
from ._request import Request
from ._rfc3986 import clean_url, normalize_separators, urlsplit
from ._rfc3986 import urljoin as rfc3986_urljoin
from .polyglot import urljoin, is_string


class SkipControl(ValueError):
    pass


# The text inside these elements is not part of the text of a <label> that
# contains them: it is either the content of an embedded control (options,
# textarea default value, button caption), the text of another (invalidly
# nested) label, fallback content, or not rendered text at all.
_LABEL_TEXT_EXCLUDED_SUBTREES = frozenset((
    'select', 'datalist', 'option', 'optgroup', 'textarea', 'button',
    'label', 'meter', 'progress', 'script', 'style', 'template', 'noscript'))


# As in browsers, the text of an <option> includes that of all its descendants
# other than scripts. The contents of a <template> are not its descendants.
_OPTION_TEXT_EXCLUDED_SUBTREES = frozenset(('script', 'template'))


def element_text(elem, excluded, skip=None):
    # Return the text of elem, including text inside nested elements, in
    # document order. Comments are ignored, as is the text inside elements
    # whose tag is in excluded or for which skip() is true. Iterative, so that deeply nested documents
    # cannot exhaust the recursion limit.
    ans = []
    if elem.text:
        ans.append(elem.text)
    # Each entry is (iterator over children, tail text to emit when done)
    stack = [(iter(elem), None)]
    while stack:
        children, tail = stack[-1]
        child = next(children, None)
        if child is None:
            stack.pop()
            if tail:
                ans.append(tail)
            continue
        if (is_string(child.tag) and
                child.tag.lower() not in excluded and
                not (skip is not None and skip(child))):
            if child.text:
                ans.append(child.text)
            stack.append((iter(child), child.tail))
        elif child.tail:
            ans.append(child.tail)
    return ''.join(ans)


# <base> elements inside these are not part of the HTML document's base URL
_BASE_EXCLUDED_SUBTREES = frozenset(('svg', 'math', 'template'))


# Elements that can have a shadow root, as can custom elements
_SHADOW_HOSTS = frozenset((
    'article', 'aside', 'blockquote', 'body', 'div', 'footer', 'h1', 'h2',
    'h3', 'h4', 'h5', 'h6', 'header', 'main', 'nav', 'p', 'section', 'span'))


def _is_declarative_shadow_root(elem, host):
    mode = elem.get('shadowrootmode')
    if mode is None or mode.lower() not in ('open', 'closed'):
        return False
    tag = host.tag.lower()
    return tag in _SHADOW_HOSTS or '-' in tag


def _iter_elements(root, excluded, shadow_roots=None):
    # Walk in document order without descending into excluded subtrees. If
    # shadow_roots is a set, the <template> elements that browsers turn into
    # shadow roots are added to it and walked, even if 'template' is excluded.
    # Use a stack so deeply nested documents cannot exhaust the recursion limit.
    hosts = set()
    stack = [(None, iter((root,)))]
    while stack:
        parent, children = stack[-1]
        elem = next(children, None)
        if elem is None:
            stack.pop()
            continue
        if not is_string(elem.tag):
            continue
        yield elem
        q = elem.tag.lower()
        descend = q not in excluded
        if (q == 'template' and shadow_roots is not None and
                parent is not None and parent not in hosts and
                _is_declarative_shadow_root(elem, parent)):
            # only the first one of a host is used
            hosts.add(parent)
            shadow_roots.add(elem)
            descend = True
        if descend:
            stack.append((elem, iter(elem)))


def _find_base_href(root):
    for elem in _iter_elements(root, _BASE_EXCLUDED_SUBTREES):
        if elem.tag.lower() == 'base':
            href = elem.get('href')
            if href is not None:
                return href


def _is_opaque(url):
    # True for URLs such as about:blank and data: URLs that have no
    # hierarchical path to resolve relative references against
    scheme, authority, path = urlsplit(url)[:3]
    return scheme is not None and authority is None and not path.startswith('/')


def resolve_base_url(root, document_url):
    '''
    Return the base URL of the document whose root element is root: the href
    of the first <base> element that has an href attribute, resolved against
    document_url. As in browsers, later <base> elements are ignored and the
    base URL applies to the whole document, including content that precedes
    the <base> element. If there is no such <base> element, or the document
    URL cannot be used as a base for relative URLs, document_url is returned.
    '''
    href = None if root is None else _find_base_href(root)
    if href is None:
        return document_url
    href = clean_url(href, base_url=document_url)
    if document_url is None:
        return href
    if _is_opaque(document_url) and urlsplit(href)[0] is None:
        # A relative URL cannot be resolved against eg about:blank
        return document_url
    return rfc3986_urljoin(document_url, href)


# The text inside these elements does not decide the direction of an element
# with dir="auto" that contains them
_DIRECTION_EXCLUDED_SUBTREES = frozenset((
    'bdi', 'script', 'style', 'template', 'textarea'))


def _dir_attribute(elem):
    value = (elem.get('dir') or '').lower()
    return value if value in ('ltr', 'rtl', 'auto') else None


def parse_control(elem, parent_of, label_text_of, default_type='text'):
    attrs = dict(elem.attrib)
    label_elem = parent_of(elem, 'label')
    if label_elem is not None:
        # A label with a for attribute labels only its target, which finds it
        # by id, so it is not added here as well. An <option> does not have the
        # id of its <select>, so it gets the label of the latter here.
        for_id = label_elem.get('for')
        if for_id is not None:
            select = (parent_of(elem, 'select')
                      if elem.tag.lower() == 'option' else None)
            if not for_id or select is None or select.get('id') != for_id:
                label_elem = None
    if label_elem is not None:
        lt = label_text_of(label_elem)
        if lt is not None:
            attrs["__label"] = lt
    ctype = attrs.get('type') or default_type
    return ctype, attrs.get('name'), attrs


def parse_input(elem, parent_of, label_text_of, attrs_map):
    ctype, name, attrs = parse_control(elem, parent_of, label_text_of)
    # These are the types of the controls made from other elements. As in
    # browsers, an <input> with an unknown type is a text field
    if ctype.lower() in ('select', 'textarea', 'submitbutton', 'resetbutton',
                         'buttonbutton'):
        ctype = 'text'
    return ctype, name, attrs


def parse_button(elem, parent_of, label_text_of, attrs_map):
    ctype, name, attrs = parse_control(
        elem, parent_of, label_text_of, default_type='submit')
    # As in browsers, a <button> with an unknown type is a submit button
    if ctype.lower() not in ('submit', 'reset', 'button'):
        ctype = 'submit'
    ctype += 'button'
    return ctype, name, attrs


def parse_option(elem, parent_of, label_text_of, attrs_map):
    ctype, name, attrs = parse_control(elem, parent_of, label_text_of)
    og = parent_of(elem, 'optgroup')
    # As in browsers, only ASCII whitespace is stripped and collapsed
    text = element_text(elem, _OPTION_TEXT_EXCLUDED_SUBTREES)
    contents = re.sub(r'[ \t\n\f\r]+', ' ', text).strip(' ')
    attrs['contents'] = contents
    attrs['value'] = attrs.get('value', contents)
    attrs['label'] = attrs.get('label', contents)
    if og is not None and og.get('disabled') is not None:
        attrs['disabled'] = 'disabled'
    sel = parent_of(elem, 'select')
    if sel is None:
        raise SkipControl()
    # As in browsers, an option in a <datalist> inside its <select> is not one
    # of the options of the <select>. A <select> that is itself inside a
    # <datalist> keeps its options
    datalist = parent_of(elem, 'datalist')
    if datalist is not None and parent_of(datalist, 'select') is sel:
        raise SkipControl()
    attrs['__select'] = sel = attrs_map[sel]['__select']
    label_elem = parent_of(elem, 'label')
    if ('__duplicate_id' in sel and label_elem is not None and
            label_elem.get('for') is not None):
        # The label refers to an earlier control with the id of this <select>
        attrs.pop('__label', None)
    return 'select', sel.get('name'), attrs


def parse_textarea(elem, parent_of, label_text_of, attrs_map):
    ctype, name, attrs = parse_control(elem, parent_of, label_text_of)
    ctype = 'textarea'
    attrs['value'] = normalize_line_endings(elem.text or u'')
    return ctype, name, attrs


def parse_select(elem, parent_of, label_text_of, attrs_map):
    ctype, name, attrs = parse_control(elem, parent_of, label_text_of)
    ctype = 'select'
    return ctype, name, {'__select': attrs}


def parse_forms(root, base_url, request_class=None, select_default=False, encoding=None):
    # base_url is the URL of the document, any <base> element is applied below
    document_url = base_url
    if request_class is None:
        request_class = Request
    forms, labels = [], []
    form_elems = []
    first_by_id = {}
    # Template contents are not part of the document until instantiated, except
    # for declarative shadow roots, which users see and can submit
    shadow_roots = set()
    all_elems = tuple(_iter_elements(root, ('template',), shadow_roots))
    # A shadow root is a separate tree, so its children have no parent here
    parent_map = {
        c: p for p in all_elems if p not in shadow_roots for c in p}
    # The shadow root that each element is in, or None for the document. Ids
    # are only unique, and can only be referred to, within one of these trees
    tree_of = {c: p for p in shadow_roots for c in p}
    id_to_labels = defaultdict(lambda: defaultdict(list))
    base_url = resolve_base_url(root, document_url)
    global_form = HTMLForm(document_url, encoding=encoding, base_url=base_url,
                           document_url=document_url)
    label_texts = {}

    def label_text_of(label_elem):
        # Cached, as a <label> can wrap many controls and walking its subtree
        # for each of them would be quadratic. Returns None if the label has
        # no text at all, otherwise its whitespace-compressed text.
        try:
            return label_texts[label_elem]
        except KeyError:
            lt = element_text(label_elem, _LABEL_TEXT_EXCLUDED_SUBTREES)
            ans = label_texts[label_elem] = (
                compress_whitespace(lt) if lt else None)
            return ans

    # Elements disabled by an ancestor <fieldset disabled>. As all_elems is in
    # document order, parents are always processed before their children.
    fieldset_disabled = set()
    fieldsets_with_legend = set()

    for e in all_elems:
        q = e.tag.lower()
        parent = parent_map.get(e)
        if parent is not None:
            tree_of[e] = tree_of.get(parent)
        tree = tree_of.get(e)
        if parent in fieldset_disabled:
            fieldset_disabled.add(e)
        elif (parent is not None and parent.tag.lower() == 'fieldset' and
                parent.get('disabled') is not None):
            if q == 'legend' and parent not in fieldsets_with_legend:
                # The contents of the first legend are not disabled
                fieldsets_with_legend.add(parent)
            else:
                fieldset_disabled.add(e)
        # The first element with this id wins, even when it isn't a form.
        element_id = e.get('id')
        if element_id:
            first_by_id.setdefault((tree, element_id), e)
        if q == 'form':
            form_elems.append(e)
        elif q == 'label':
            for_id = e.get('for')
            if for_id is not None:
                label = Label(label_text_of(e), for_id)
                labels.append(label)
                id_to_labels[tree][for_id].append(label)

    def parent_of(elem, parent_name):
        q = elem
        while True:
            q = parent_map.get(q)
            if q is None:
                return
            if q.tag.lower() == parent_name:
                return q

    auto_directions = {}

    def direction_of(control_elem):
        # The direction of an <input> or <textarea> as defined by the HTML
        # standard. auto means that it depends on the value of the control.
        value = _dir_attribute(control_elem)
        if value is not None:
            return value
        if (control_elem.tag.lower() == 'input' and
                control_elem.get('type', '').lower() == 'tel'):
            return 'ltr'
        q = control_elem
        while True:
            parent = parent_map.get(q)
            # the parent of the top of a shadow tree is the host of the tree
            q = parent_map.get(tree_of.get(q)) if parent is None else parent
            if q is None:
                return 'ltr'
            value = _dir_attribute(q)
            if value == 'auto' or (value is None and q.tag.lower() == 'bdi'):
                if q not in auto_directions:
                    text = element_text(
                        q, _DIRECTION_EXCLUDED_SUBTREES, _dir_attribute)
                    auto_directions[q] = text_direction(text) or 'ltr'
                return auto_directions[q]
            if value is not None:
                return value

    forms_map = {}
    for form_elem in form_elems:
        name = form_elem.get('name') or None
        action = form_elem.get('action') or None
        method = form_method(form_elem.get('method'))
        enctype = form_enctype(form_elem.get('enctype'))
        if action:
            action = urljoin(base_url, normalize_separators(action, base_url))
        else:
            # A missing or empty action submits to the document URL, not to
            # the base URL
            action = base_url if document_url is None else document_url
        form = HTMLForm(action, method, enctype, name, form_elem.attrib,
                        request_class, forms, labels,
                        id_to_labels[tree_of.get(form_elem)],
                        encoding=form_encoding(
                            form_elem.get('accept-charset'), encoding),
                        base_url=base_url, document_url=document_url)
        forms_map[form_elem] = form
        forms.append(form)

    attrs_map = {}
    control_names = {
        'option': parse_option,
        'button': parse_button,
        'input': parse_input,
        'textarea': parse_textarea,
        'select': parse_select,
    }
    # As in browsers, a label refers to only one of the controls that share an
    # id, the first one that is not hidden
    id_owners = {}
    for elem in all_elems:
        q = elem.tag.lower()
        if q in control_names and q != 'option' and not (
                q == 'input' and elem.get('type', '').lower() == 'hidden'):
            id_owners.setdefault((tree_of.get(elem), elem.get('id')), elem)

    for i, elem in enumerate(all_elems):
        q = elem.tag.lower()
        cfunc = control_names.get(q)
        if cfunc is not None:
            try:
                control_type, control_name, attrs = cfunc(
                    elem, parent_of, label_text_of, attrs_map)
            except SkipControl:
                continue
            # Options belong to the select's form, which can be elsewhere.
            owner = attrs['__select'] if q == 'option' else elem
            fid = owner.get('form')
            # As in browsers, a form attribute that does not name a form
            # means there is no form, even inside a <form>
            if fid is None:
                form_elem = parent_of(elem, 'form')
            else:
                form_elem = first_by_id.get((tree_of.get(elem), fid))
            form = forms_map.get(form_elem, global_form)
            if q != 'option' and elem in fieldset_disabled:
                # Controls read their disabled state from attrs, so it shows
                # up in control.attrs/item.attrs, the element is not modified.
                # For <select>, __select is shared with its <option>s.
                control_attrs = attrs['__select'] if q == 'select' else attrs
                control_attrs.setdefault('disabled', 'disabled')
            attrs_map[elem] = attrs
            if q in ('input', 'textarea') and attrs.get('dirname'):
                attrs['__direction'] = direction_of(elem)
            key = tree_of.get(elem), elem.get('id')
            if q != 'option' and id_owners.get(key, elem) is not elem:
                control_attrs = attrs['__select'] if q == 'select' else attrs
                control_attrs['__duplicate_id'] = True
            form.new_control(
                control_type,
                control_name,
                attrs,
                index=i * 10,
                select_default=select_default)

    for form in forms:
        form.fixup()
    global_form.fixup()

    return forms, global_form
