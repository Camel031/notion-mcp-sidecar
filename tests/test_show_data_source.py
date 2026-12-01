from fake_notion import todo_schema_json
from show_data_source import describe_schema


def test_describe_schema_lists_types_and_option_counts() -> None:
    lines = describe_schema(todo_schema_json())
    assert "Hard deadline [date]" in lines
    project_line = next(line for line in lines if line.startswith("Project "))
    assert project_line.startswith("Project [select] (8 options): ")
    assert "工作" in project_line
