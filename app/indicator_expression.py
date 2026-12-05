"""Expand bounded user-defined expression functions without executing code."""
import ast
from copy import deepcopy


def expand_expression(definition, builtins, fail):
    functions = definition.functions
    parameters = definition.parameters
    parsed = {}
    for name, function in functions.items():
        try:
            parsed[name] = ast.parse(function.expression, mode='eval').body
        except (SyntaxError, RecursionError):
            fail('组合函数 ' + name + ' 的语法不正确')
    used_functions, used_parameters = set(), set()
    budget = [2000]

    def bounded(tree):
        for count, _ in enumerate(ast.walk(tree), 1):
            if count > 180:
                fail('展开后的公式过长，请拆分为多个指标')
        return tree

    def expand(node, scope, stack=(), depth=0):
        budget[0] -= 1
        if budget[0] < 0 or depth > 32:
            fail('组合函数展开过大，请拆分为多个指标')
        if isinstance(node, ast.Name):
            if node.id in scope:
                if not stack and node.id in parameters:
                    used_parameters.add(node.id)
                return deepcopy(bounded(scope[node.id]))
            fail('未定义的输入或参数：' + node.id)
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.keywords:
                fail('仅允许按位置调用已定义函数')
            name = node.func.id
            if name not in builtins and name not in functions:
                fail('未定义的函数：' + name)
            args = [expand(a, scope, stack, depth + 1) for a in node.args]
            if name in functions:
                if name in stack or len(stack) >= 8:
                    fail('组合函数不能递归或超过8层调用')
                fn = functions[name]
                if len(args) != len(fn.arguments):
                    fail(name + ' 的参数数量不正确')
                used_functions.add(name)
                return bounded(expand(parsed[name], dict(zip(fn.arguments, args)), stack + (name,), depth + 1))
            return ast.Call(func=ast.Name(id=name, ctx=ast.Load()), args=args, keywords=[])
        if isinstance(node, ast.Constant):
            return deepcopy(node)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            return ast.BinOp(left=expand(node.left, scope, stack, depth+1), op=node.op,
                             right=expand(node.right, scope, stack, depth+1))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return ast.UnaryOp(op=node.op, operand=expand(node.operand, scope, stack, depth+1))
        if isinstance(node, ast.Compare) and len(node.ops)==1 and isinstance(node.ops[0], (ast.Gt, ast.GtE, ast.Lt, ast.LtE, ast.Eq, ast.NotEq)):
            return ast.Compare(left=expand(node.left, scope, stack, depth+1), ops=node.ops,
                               comparators=[expand(node.comparators[0], scope, stack, depth+1)])
        fail('公式含不支持的操作')

    try:
        root = ast.parse(definition.expression, mode='eval').body
    except (SyntaxError, RecursionError):
        fail('公式语法不正确')
    scope = {k:ast.Name(id=k, ctx=ast.Load()) for k in definition.inputs}
    scope.update({k:ast.Constant(value=int(v) if float(v).is_integer() else v) for k,v in parameters.items()})
    tree = expand(root, scope)
    if used_functions != set(functions):
        fail('请移除未使用的组合函数：' + ','.join(sorted(set(functions)-used_functions)))
    if used_parameters != set(parameters):
        fail('请移除未使用的参数：' + ','.join(sorted(set(parameters)-used_parameters)))
    bounded(tree)
    return ast.unparse(tree)
