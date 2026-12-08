"""fx/Py 是编辑器控件能力，不是参数字段的 supportsXxx 开关。"""

from rpa_core.catalog import load_catalog
from rpa_core.model.editor_caps import declared_capabilities


def test_editor_capabilities_are_declarative():
    text = declared_capabilities({"x-editor": "textbox", "type": "string"})
    spin = declared_capabilities({"x-editor": "spin", "type": "integer"})
    select = declared_capabilities({
        "x-editor": "select", "type": "string", "x-variable-options": True,
    })
    code = declared_capabilities({"x-editor": "code", "type": "string"})
    check = declared_capabilities({"x-editor": "checkbox", "type": "boolean"})
    assert (text["x-fx"], text["x-python"]) == (True, True)
    assert (spin["x-fx"], spin["x-python"]) == (True, True)
    assert select["x-fx"] is False and select["x-python"] is False
    assert select["x-fx-mode"] == "options" and select["x-variable-options"] is True
    assert (code["x-fx"], code["x-python"]) == (True, False)
    assert (check["x-fx"], check["x-python"]) == (False, False)


def test_real_fields_read_the_same_capability_table():
    catalog = load_catalog("commands")
    fields = catalog["browser.getDetails"].input_schema["properties"]
    spin = declared_capabilities(fields["timeoutMs"])
    select = declared_capabilities(fields["infoType"])
    script = catalog["browser.executeScript"].input_schema["properties"]["script"]
    code = declared_capabilities(script)
    assert spin["x-fx"] and spin["x-python"]
    assert not select["x-fx"] and not select["x-python"]
    assert code["x-fx"] and not code["x-python"]


def test_variable_scopes_expose_types_and_numeric_method():
    from rpa_core.model.variable_types import method_declarations

    methods = method_declarations("webPage")
    assert methods["get_url"]["returns"] == "string"
    assert all(decl["returns"] == "string" for decl in methods.values())
    assert method_declarations("string")["len"]["returns"] == "number"


def test_legacy_expression_flags_do_not_override_explicit_editor():
    field = {"x-editor": "spin", "x-fx": False, "x-python": False}
    caps = declared_capabilities(field)
    assert caps["x-fx"] and caps["x-python"]
