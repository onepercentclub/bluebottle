window.djq = window.djq || {};

function uploadQuillImage(file) {
    return fetch('/api/files/images', {
        method: 'POST',
        body: file,
        headers: {
            'Content-Disposition': 'attachement; filename="' + file.name + '"'
        }
    }).then(function (response) {
        return response.json();
    }).then(function (data) {
        return data.links.cover;
    });
}

var QUILL_COLORS = [
    '#000000', '#434343', '#666666', '#999999', '#cccccc',
    '#b71c1c', '#e53935', '#f57c00', '#fbc02d',
    '#43a047', '#1b5e20',
    '#1e88e5', '#1565c0', '#283593',
    '#6a1b9a', '#8e24aa',
    '#795548', '#607d8b'
];

function registerButtonLink() {
    if (Quill.imports['formats/buttonLink']) {
        return;
    }
    var Link = Quill.import('formats/link');

    class ButtonLink extends Link {
        static blotName = 'buttonLink';
        static tagName = 'a';
        static className = 'quill-button-link';

        static create(value) {
            var node = super.create(value);
            node.setAttribute('href', value);
            node.classList.add('quill-button-link', 'inline-flex', 'items-center', 'new-btn__small--pri');
            return node;
        }

        format(name, value) {
            if (name !== this.statics.blotName || !value) {
                super.format(name, value);
            } else {
                this.domNode.setAttribute('href', this.constructor.sanitize(value));
            }
        }

        static formats(node) {
            return node.getAttribute('href');
        }
    }

    Quill.register(ButtonLink);
    Quill.import('ui/icons')['buttonLink'] = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><rect x="0" fill="none" width="20" height="20"/><g><path d="M17 5H3c-1.1 0-2 .9-2 2v6c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V7c0-1.1-.9-2-2-2zm1 7c0 .6-.4 1-1 1H3c-.6 0-1-.4-1-1V7c0-.6.4-1 1-1h14c.6 0 1 .4 1 1v5z"/></g></svg>';
}

function buildQuillConfig(config, editor) {
    config.modules = config.modules || {};
    config.modules.imageUploader = {upload: uploadQuillImage};
    Quill.register({'modules/imageUploader': ImageUploader}, true);
    Quill.register({'modules/htmlEditButton': htmlEditButton}, true);
    registerButtonLink();

    var colors = [
        editor.getAttribute('data-action-color'),
        editor.getAttribute('data-description-color')
    ].filter(Boolean).concat(QUILL_COLORS);

    config.modules.toolbar = {
        container: [
            [{'header': [2, 3, 4]}],
            ['bold', 'italic'],
            ['link', 'buttonLink'],
            [{'list': 'ordered'}, {'list': 'bullet'}],
            [{'color': colors}],
            [{'align': ['', 'center', 'right']}],
            ['clean']
        ],
        handlers: {
            buttonLink: function (value) {
                if (!value) {
                    return;
                }
                var range = this.quill.getSelection();
                if (!range) {
                    alert('Make a selection first.');
                    return;
                }
                this.quill.format('buttonLink', this.quill.getText(range));
                var fmt = this.quill.getFormat(range);
                var currentHref = fmt.buttonLink || fmt.link || '';
                this.quill.theme?.tooltip?.edit?.('buttonLink', currentHref);
            }
        }
    };
    config.modules.htmlEditButton = {
        buttonHTML: '&lt;&gt;',
        buttonTitle: 'Show HTML source',
        syntax: false
    };
    return config;
}

function patchButtonLinkTooltip(quill) {
    var tooltip = quill.theme?.tooltip;
    if (!tooltip || tooltip.__patchedForButtonLink) {
        return;
    }
    var originalSave = tooltip.save.bind(tooltip);

    tooltip.save = function () {
        if (this.root.getAttribute('data-mode') === 'buttonLink') {
            var range = this.linkRange || this.quill.getSelection(true);
            this.quill.formatText(range, 'buttonLink', this.textbox.value || '', Quill.sources.USER);
            this.hide();
        } else {
            originalSave();
        }
    };
    tooltip.__patchedForButtonLink = true;

    quill.root.addEventListener('click', function (e) {
        var a = e.target.closest('a.quill-button-link');
        if (!a) {
            return;
        }
        var blot = Quill.find(a);
        if (blot) {
            quill.setSelection(quill.getIndex(blot), blot.length(), Quill.sources.SILENT);
        }
        tooltip.edit('buttonLink', a.getAttribute('href') || '');
        e.preventDefault();
    });
}

function applyInitialContent(wrapper, editor, input) {
    var delta = editor.getAttribute('data-delta');
    var html = editor.getAttribute('data-html');

    if (delta) {
        wrapper.quill.setContents(JSON.parse(delta));
        return;
    }
    if (html) {
        wrapper.quill.clipboard.dangerouslyPasteHTML(0, html);
        return;
    }
    if (!input.value) {
        return;
    }
    try {
        var stored = JSON.parse(input.value);
        wrapper.quill.setContents(JSON.parse(stored.delta));
    } catch (e) {
        wrapper.quill.clipboard.dangerouslyPasteHTML(0, input.value);
    }
}

function syncQuillInput(wrapper) {
    if (!wrapper || !wrapper.quill || !wrapper.targetInput || !wrapper.targetDiv) {
        return;
    }
    var editorHtml = wrapper.targetDiv.getElementsByClassName('ql-editor')[0].innerHTML;
    wrapper.targetInput.value = JSON.stringify({
        delta: JSON.stringify(wrapper.quill.getContents()),
        html: editorHtml
    });
}

function initBluebottleQuill(fieldId) {
    var editor = document.getElementById('quill-' + fieldId);
    var input = document.getElementById('quill-input-' + fieldId);

    if (!editor || !input) {
        return null;
    }
    if (fieldId.indexOf('__prefix__') !== -1 || editor.closest('.empty-form')) {
        return null;
    }
    if (editor.classList.contains('ql-container') || window.djq[fieldId]) {
        return window.djq[fieldId] || null;
    }

    var wrapper = new QuillWrapper(
        editor.id,
        input.id,
        buildQuillConfig(JSON.parse(editor.getAttribute('data-config')), editor)
    );
    patchButtonLinkTooltip(wrapper.quill);
    applyInitialContent(wrapper, editor, input);
    syncQuillInput(wrapper);
    window.djq[fieldId] = wrapper;
    return wrapper;
}

function initQuillWidgets(root) {
    if (!root || !root.querySelectorAll) {
        return;
    }
    root.querySelectorAll('.django-quill-widget[data-type="django-quill"]').forEach(function (editor) {
        initBluebottleQuill(editor.id.replace(/^quill-/, ''));
    });
}

document.addEventListener('formset:added', function (event) {
    initQuillWidgets(event.target);
});

if (window.django && django.jQuery) {
    django.jQuery(document).on('inline-group-row:added', function (event, $row) {
        initQuillWidgets($row && $row[0]);
    });
}

document.addEventListener('submit', function () {
    Object.keys(window.djq).forEach(function (fieldId) {
        syncQuillInput(window.djq[fieldId]);
    });
}, true);

window.initBluebottleQuill = initBluebottleQuill;
